#!/usr/bin/env python3
"""
Camera de Seguranca Caseira
Transforma uma webcam comum em camera de seguranca com:
  - video e audio ao vivo pelo navegador (de qualquer lugar, via tunel seguro)
  - falar pelo alto-falante do computador e tocar alarme
  - deteccao de movimento (e de barulho, opcional)
  - gravacao automatica apenas quando ha movimento (com alguns segundos antes)
  - alertas no celular (Telegram e/ou ntfy) com foto e video
  - painel para assistir, baixar e apagar as gravacoes

Uso:
  python app.py               inicia a camera
  python app.py --configurar  assistente de configuracao
  python app.py --cameras     lista as cameras encontradas
"""

import asyncio
import base64
import collections
import datetime as dt
import hashlib
import hmac
import json
import logging
import os
import platform
import queue
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

import cv2
import numpy as np
from aiohttp import ClientSession, ClientTimeout, FormData, WSMsgType, web

VERSAO = "1.0.0"
BASE = Path(__file__).resolve().parent
PASTA_GRAV = BASE / "gravacoes"
PASTA_WEB = BASE / "web"
ARQ_CONFIG = BASE / "config.json"
IS_WIN = platform.system() == "Windows"
IS_MAC = platform.system() == "Darwin"

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

PADRAO = {
    "senha": "",
    "porta": 8080,
    "nome_camera": "Minha Casa",
    "camera_indice": 0,
    "largura": 1280,
    "altura": 720,
    "fps": 15,
    "girar_imagem": 0,
    "espelhar_imagem": False,
    "armado": True,
    "sensibilidade": 6,
    "quadros_confirmacao": 3,
    "segundos_pre_movimento": 3,
    "segundos_pos_movimento": 10,
    "duracao_maxima_clipe": 180,
    "intervalo_alertas_segundos": 60,
    "dias_para_manter": 15,
    "limite_gb": 20,
    "audio_ativo": True,
    "microfone_dispositivo": None,
    "altofalante_dispositivo": None,
    "detectar_som": False,
    "limiar_som": 2500,
    "alarme_local_ao_detectar": False,
    "telegram_token": "",
    "telegram_chat_id": "",
    "telegram_enviar_video": True,
    "ntfy_servidor": "https://ntfy.sh",
    "ntfy_topico": "",
    "tunel_cloudflare": True,
    "impedir_suspensao": True,
    "segredo": "",
}

log = logging.getLogger("camera")


# ---------------------------------------------------------------- config

def carregar_config():
    cfg = dict(PADRAO)
    if ARQ_CONFIG.exists():
        try:
            cfg.update(json.loads(ARQ_CONFIG.read_text(encoding="utf-8")))
        except Exception as e:
            print(f"Erro lendo config.json ({e}). Usando padroes.")
    if not cfg.get("segredo"):
        cfg["segredo"] = secrets.token_hex(32)
    salvar_config(cfg)
    return cfg


def salvar_config(cfg):
    tmp = ARQ_CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, ARQ_CONFIG)


def configurar_log():
    PASTA_GRAV.mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s", "%d/%m %H:%M:%S")
    log.setLevel(logging.INFO)
    h1 = logging.StreamHandler(sys.stdout)
    h1.setFormatter(fmt)
    h2 = logging.FileHandler(BASE / "camera.log", encoding="utf-8")
    h2.setFormatter(fmt)
    log.addHandler(h1)
    log.addHandler(h2)


def achar_ffmpeg():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return shutil.which("ffmpeg")


def achar_cloudflared():
    for nome in ("cloudflared.exe", "cloudflared"):
        p = BASE / nome
        if p.exists():
            return str(p)
    return shutil.which("cloudflared")


# ---------------------------------------------------------------- audio

class Audio:
    """Captura o microfone, toca audio no alto-falante e guarda trechos para os clipes."""

    TAXA = 16000
    BLOCO = 1600  # 100 ms

    def __init__(self, cfg, central):
        self.cfg = cfg
        self.central = central
        self.entrada_ok = False
        self.saida_ok = False
        self.nivel = 0.0
        self.pre = collections.deque(maxlen=int(cfg["segundos_pre_movimento"] * 10) + 20)
        self.gravacao = None
        self.trava = threading.Lock()
        self.ouvintes = set()
        self.fila_saida = queue.Queue(maxsize=600)
        self._resto = b""
        self._streams = []
        self.alarme_ate = 0

    def iniciar(self):
        if not self.cfg["audio_ativo"]:
            log.info("Audio desativado na configuracao.")
            return
        try:
            import sounddevice as sd
        except Exception as e:
            log.warning(f"Audio indisponivel ({e}). A camera vai funcionar sem som.")
            return
        try:
            s = sd.RawInputStream(samplerate=self.TAXA, channels=1, dtype="int16",
                                  blocksize=self.BLOCO, callback=self._cb_entrada,
                                  device=self.cfg["microfone_dispositivo"])
            s.start()
            self._streams.append(s)
            self.entrada_ok = True
            log.info("Microfone ativo.")
        except Exception as e:
            log.warning(f"Nao consegui abrir o microfone: {e}")
        try:
            s = sd.RawOutputStream(samplerate=self.TAXA, channels=1, dtype="int16",
                                   blocksize=self.BLOCO, callback=self._cb_saida,
                                   device=self.cfg["altofalante_dispositivo"])
            s.start()
            self._streams.append(s)
            self.saida_ok = True
            log.info("Alto-falante ativo.")
        except Exception as e:
            log.warning(f"Nao consegui abrir o alto-falante: {e}")

    def parar(self):
        for s in self._streams:
            try:
                s.stop()
                s.close()
            except Exception:
                pass

    def _cb_entrada(self, indata, frames, t, status):
        dados = bytes(indata)
        agora = time.time()
        self.pre.append((agora, dados))
        with self.trava:
            if self.gravacao is not None:
                self.gravacao.append(dados)
        arr = np.frombuffer(dados, dtype=np.int16).astype(np.float32)
        self.nivel = float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0
        for q in list(self.ouvintes):
            self.central.chamar_no_loop(_por_na_fila, q, dados)
        if (self.cfg["detectar_som"] and self.cfg["armado"]
                and self.nivel > self.cfg["limiar_som"] and time.time() > self.alarme_ate):
            self.central.camera.disparar("som")

    def _cb_saida(self, outdata, frames, t, status):
        precisa = len(outdata)
        buf = self._resto
        while len(buf) < precisa:
            try:
                buf += self.fila_saida.get_nowait()
            except queue.Empty:
                break
        usar, self._resto = buf[:precisa], buf[precisa:]
        outdata[:len(usar)] = usar
        if len(usar) < precisa:
            outdata[len(usar):] = b"\x00" * (precisa - len(usar))

    def iniciar_gravacao(self, desde_ts):
        with self.trava:
            self.gravacao = [d for (ts, d) in list(self.pre) if ts >= desde_ts]

    def parar_gravacao(self):
        with self.trava:
            g, self.gravacao = self.gravacao, None
        return b"".join(g or [])

    def tocar(self, pcm_bytes):
        if not self.saida_ok:
            return
        # evita que o proprio som tocado dispare a deteccao de barulho
        dur = len(pcm_bytes) / (2 * self.TAXA)
        self.alarme_ate = max(self.alarme_ate, time.time() + self.fila_saida.qsize() * 0.1 + dur + 1.5)
        for i in range(0, len(pcm_bytes), self.BLOCO * 2):
            try:
                self.fila_saida.put_nowait(pcm_bytes[i:i + self.BLOCO * 2])
            except queue.Full:
                break

    def alarme(self, segundos=10):
        if not self.saida_ok:
            return False
        self.parar_som()
        self.alarme_ate = time.time() + segundos + 1
        t = np.arange(int(self.TAXA * segundos)) / self.TAXA
        freq = 700 + 500 * (np.sin(2 * np.pi * 0.8 * t) > 0)
        fase = 2 * np.pi * np.cumsum(freq) / self.TAXA
        onda = (np.sign(np.sin(fase)) * 0.45 * 32767).astype(np.int16)
        self.tocar(onda.tobytes())
        return True

    def parar_som(self):
        while True:
            try:
                self.fila_saida.get_nowait()
            except queue.Empty:
                break
        self._resto = b""


def _por_na_fila(q, dados):
    try:
        q.put_nowait(dados)
    except asyncio.QueueFull:
        pass


# ---------------------------------------------------------------- camera

class Camera(threading.Thread):
    def __init__(self, cfg, central):
        super().__init__(daemon=True, name="camera")
        self.cfg = cfg
        self.central = central
        self.rodando = True
        self.status = "iniciando"
        self.fps_real = 0.0
        self.quadro_vivo = None
        self.quadro_id = 0
        self.trava_jpeg = threading.Lock()
        self.cache_jpeg = {}
        self.fundo = None
        self.mov_consecutivo = 0
        self.movimento = False
        self.ultimo_mov = 0.0
        self.gatilho = None
        self.pre = collections.deque()
        self.gravando = False
        self.writer = None
        self.clipe = None
        self.inicio_cam = time.time()

    # ---- utilidades
    def disparar(self, motivo):
        self.gatilho = (time.time(), motivo)

    def area_minima(self):
        s = max(1, min(10, int(self.cfg["sensibilidade"])))
        return 5.0 * (0.02 ** ((s - 1) / 9))  # % da imagem: 5% (s=1) ate 0,1% (s=10)

    def abrir(self):
        idx = self.cfg["camera_indice"]
        if isinstance(idx, str) and idx.isdigit():
            idx = int(idx)
        cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW) if (IS_WIN and isinstance(idx, int)) else cv2.VideoCapture(idx)
        if not cap.isOpened():
            return None
        if isinstance(idx, int):
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.cfg["largura"])
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.cfg["altura"])
            cap.set(cv2.CAP_PROP_FPS, self.cfg["fps"])
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        return cap

    def jpeg(self, modo="hd"):
        with self.trava_jpeg:
            q = self.quadro_vivo
            qid = self.quadro_id
            if q is None:
                return None, 0
            chave = (modo, qid)
            if chave in self.cache_jpeg:
                return self.cache_jpeg[chave], qid
            img = q
            qualidade = 75
            if modo == "eco":
                h, w = q.shape[:2]
                if w > 640:
                    img = cv2.resize(q, (640, int(640 * h / w)), interpolation=cv2.INTER_AREA)
                qualidade = 55
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, qualidade])
            if not ok:
                return None, 0
            dados = buf.tobytes()
            self.cache_jpeg = {k: v for k, v in self.cache_jpeg.items() if k[1] == qid}
            self.cache_jpeg[chave] = dados
            return dados, qid

    # ---- laco principal
    def run(self):
        while self.rodando:
            cap = self.abrir()
            if cap is None:
                self.status = "camera nao encontrada"
                log.error(f"Nao consegui abrir a camera {self.cfg['camera_indice']}. Tentando de novo em 5s...")
                time.sleep(5)
                continue
            self.status = "ok"
            self.fundo = None
            self.inicio_cam = time.time()
            log.info("Camera aberta.")
            falhas = 0
            ultimo = 0.0
            contagem, t_fps = 0, time.time()
            intervalo = 1.0 / max(1, self.cfg["fps"])
            idx = self.cfg["camera_indice"]
            eh_arquivo = isinstance(idx, str) and os.path.isfile(idx)
            while self.rodando:
                if eh_arquivo:  # arquivo de video (testes): le em tempo real
                    time.sleep(max(0.0, intervalo - (time.time() - ultimo)))
                ok, quadro = cap.read()
                if not ok or quadro is None:
                    falhas += 1
                    if falhas > 50 or eh_arquivo:
                        log.warning("A camera parou de responder. Reabrindo...")
                        break
                    time.sleep(0.05)
                    continue
                falhas = 0
                agora = time.time()
                if agora - ultimo < intervalo * 0.9:
                    continue
                ultimo = agora
                contagem += 1
                if agora - t_fps >= 2:
                    self.fps_real = contagem / (agora - t_fps)
                    contagem, t_fps = 0, agora
                try:
                    self.processar(quadro, agora)
                except Exception:
                    log.exception("Erro processando quadro")
            cap.release()
            self.status = "reconectando"
            time.sleep(1)
        if self.gravando:
            self.finalizar_clipe(time.time())

    def ajustar(self, q):
        g = int(self.cfg.get("girar_imagem") or 0)
        if g == 90:
            q = cv2.rotate(q, cv2.ROTATE_90_CLOCKWISE)
        elif g == 180:
            q = cv2.rotate(q, cv2.ROTATE_180)
        elif g == 270:
            q = cv2.rotate(q, cv2.ROTATE_90_COUNTERCLOCKWISE)
        if self.cfg.get("espelhar_imagem"):
            q = cv2.flip(q, 1)
        return q

    def carimbar(self, q, agora):
        texto = dt.datetime.fromtimestamp(agora).strftime("%d/%m/%Y %H:%M:%S")
        texto = f"{self.cfg['nome_camera']}  {texto}"
        esc = max(0.5, q.shape[1] / 1600)
        esp = max(1, int(esc * 2))
        pos = (10, int(30 * esc) + 5)
        cv2.putText(q, texto, pos, cv2.FONT_HERSHEY_SIMPLEX, esc, (0, 0, 0), esp + 3, cv2.LINE_AA)
        cv2.putText(q, texto, pos, cv2.FONT_HERSHEY_SIMPLEX, esc, (255, 255, 255), esp, cv2.LINE_AA)

    def detectar(self, q, agora):
        h, w = q.shape[:2]
        lw = 320
        lh = int(lw * h / w)
        peq = cv2.resize(q, (lw, lh), interpolation=cv2.INTER_AREA)
        cinza = cv2.GaussianBlur(cv2.cvtColor(peq, cv2.COLOR_BGR2GRAY), (21, 21), 0)
        if self.fundo is None:
            self.fundo = cinza.astype(np.float32)
            return False, []
        delta = cv2.absdiff(cinza, cv2.convertScaleAbs(self.fundo))
        cv2.accumulateWeighted(cinza, self.fundo, 0.04)
        if agora - self.inicio_cam < 4:  # tempo para a camera ajustar exposicao
            return False, []
        _, mascara = cv2.threshold(delta, 25, 255, cv2.THRESH_BINARY)
        mascara = cv2.dilate(mascara, None, iterations=2)
        contornos, _ = cv2.findContours(mascara, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        area_total = 0.0
        caixas = []
        fx, fy = w / lw, h / lh
        for c in contornos:
            a = cv2.contourArea(c)
            if a < 30:
                continue
            area_total += a
            x, y, cw, ch = cv2.boundingRect(c)
            caixas.append((int(x * fx), int(y * fy), int(cw * fx), int(ch * fy)))
        pct = 100.0 * area_total / (lw * lh)
        if pct >= self.area_minima():
            self.mov_consecutivo += 1
        else:
            self.mov_consecutivo = 0
        return self.mov_consecutivo >= max(1, int(self.cfg["quadros_confirmacao"])), caixas

    def processar(self, quadro, agora):
        quadro = self.ajustar(quadro)
        mov, caixas = self.detectar(quadro, agora)
        self.carimbar(quadro, agora)

        motivo = "movimento" if mov else None
        if self.gatilho and agora - self.gatilho[0] < 2:
            motivo = self.gatilho[1]
            self.gatilho = None
        self.movimento = mov

        # buffer de alguns segundos antes do movimento
        self.pre.append((agora, quadro))
        limite = agora - self.cfg["segundos_pre_movimento"]
        while self.pre and self.pre[0][0] < limite:
            self.pre.popleft()

        if motivo:
            if motivo == "manual" or self.cfg["armado"]:
                self.ultimo_mov = agora
                if not self.gravando:
                    self.iniciar_clipe(agora, motivo, quadro, caixas)
                elif self.clipe:
                    self.clipe["motivos"].add(motivo)

        if self.gravando:
            self.writer.write(quadro)
            self.clipe["quadros"] += 1
            self.clipe["fim"] = agora
            if (agora - self.ultimo_mov > self.cfg["segundos_pos_movimento"]
                    or agora - self.clipe["inicio"] > self.cfg["duracao_maxima_clipe"]):
                self.finalizar_clipe(agora)

        vivo = quadro
        if caixas and mov:
            vivo = quadro.copy()
            for (x, y, cw, ch) in caixas:
                cv2.rectangle(vivo, (x, y), (x + cw, y + ch), (0, 0, 255), 2)
        if self.gravando:
            if vivo is quadro:
                vivo = quadro.copy()
            cv2.circle(vivo, (vivo.shape[1] - 25, 25), 10, (0, 0, 255), -1)
        with self.trava_jpeg:
            self.quadro_vivo = vivo
            self.quadro_id += 1

    # ---- gravacao
    def iniciar_clipe(self, agora, motivo, quadro, caixas):
        nome = dt.datetime.fromtimestamp(agora).strftime("%Y-%m-%d_%H-%M-%S")
        h, w = quadro.shape[:2]
        tmp = PASTA_GRAV / f".{nome}.avi"
        self.writer = cv2.VideoWriter(str(tmp), cv2.VideoWriter_fourcc(*"MJPG"), self.cfg["fps"], (w, h))
        if not self.writer.isOpened():
            log.error("Nao consegui criar o arquivo de gravacao.")
            self.writer = None
            return
        inicio = self.pre[0][0] if self.pre else agora
        n = 0
        for (_, q) in list(self.pre)[:-1]:
            if q.shape[:2] == (h, w):
                self.writer.write(q)
                n += 1
        self.central.audio.iniciar_gravacao(inicio)
        foto = quadro.copy()
        for (x, y, cw, ch) in caixas:
            cv2.rectangle(foto, (x, y), (x + cw, y + ch), (0, 0, 255), 2)
        ok, buf = cv2.imencode(".jpg", foto, [cv2.IMWRITE_JPEG_QUALITY, 80])
        foto_jpg = buf.tobytes() if ok else None
        if foto_jpg:
            (PASTA_GRAV / f"{nome}.jpg").write_bytes(foto_jpg)
        self.clipe = {"nome": nome, "tmp": tmp, "inicio": inicio, "fim": agora, "quadros": n,
                      "motivos": {motivo}, "deteccao": agora}
        self.gravando = True
        log.info(f"Gravando ({motivo}): {nome}")
        self.central.evento_movimento(nome, motivo, foto_jpg)
        if self.cfg["alarme_local_ao_detectar"] and motivo != "manual":
            self.central.audio.alarme(8)

    def finalizar_clipe(self, agora):
        if not self.gravando:
            return
        self.gravando = False
        clipe = self.clipe
        self.clipe = None
        try:
            self.writer.release()
        except Exception:
            pass
        self.writer = None
        clipe["audio"] = self.central.audio.parar_gravacao()
        threading.Thread(target=self.central.converter_clipe, args=(clipe,), daemon=True).start()


# ---------------------------------------------------------------- central

class Central:
    def __init__(self, cfg):
        self.cfg = cfg
        self.loop = None
        self.http = None
        self.url_publica = None
        self.ws_eventos = set()
        self.ultimo_alerta = 0.0
        self.ffmpeg = achar_ffmpeg()
        self.audio = Audio(cfg, self)
        self.camera = Camera(cfg, self)
        self.trava_cfg = threading.Lock()
        self.historico = collections.deque(maxlen=50)

    def chamar_no_loop(self, fn, *args):
        if self.loop and not self.loop.is_closed():
            try:
                self.loop.call_soon_threadsafe(fn, *args)
            except RuntimeError:
                pass

    def rodar_async(self, coro):
        if self.loop and not self.loop.is_closed():
            return asyncio.run_coroutine_threadsafe(coro, self.loop)
        coro.close()

    def salvar(self):
        with self.trava_cfg:
            salvar_config(self.cfg)

    # ---- eventos vindos da thread da camera
    def evento_movimento(self, nome, motivo, foto_jpg):
        agora = time.time()
        texto_motivo = {"movimento": "Movimento detectado", "som": "Barulho detectado",
                        "manual": "Gravacao manual iniciada"}.get(motivo, motivo)
        hora = dt.datetime.fromtimestamp(agora).strftime("%d/%m %H:%M:%S")
        ev = {"tipo": "movimento", "motivo": motivo, "texto": texto_motivo, "hora": hora, "clipe": nome}
        self.historico.appendleft(ev)
        self.rodar_async(self.difundir(ev))
        if motivo != "manual" and agora - self.ultimo_alerta >= self.cfg["intervalo_alertas_segundos"]:
            self.ultimo_alerta = agora
            msg = f"{texto_motivo} em {self.cfg['nome_camera']} as {hora}."
            self.rodar_async(self.notificar(msg, foto_jpg))

    def converter_clipe(self, c):
        nome = c["nome"]
        final = PASTA_GRAV / f"{nome}.mp4"
        dur = max(0.5, c["fim"] - c["inicio"])
        fps_real = max(1.0, min(60.0, c["quadros"] / dur)) if c["quadros"] else self.cfg["fps"]
        ok = False
        if self.ffmpeg:
            pcm = PASTA_GRAV / f".{nome}.pcm"
            cmd = [self.ffmpeg, "-y", "-loglevel", "error", "-r", f"{fps_real:.3f}", "-i", str(c["tmp"])]
            if c["audio"]:
                pcm.write_bytes(c["audio"])
                cmd += ["-f", "s16le", "-ar", str(Audio.TAXA), "-ac", "1", "-i", str(pcm)]
            cmd += ["-vf", "scale=out_range=tv,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26"]
            if c["audio"]:
                cmd += ["-c:a", "aac", "-b:a", "64k", "-shortest"]
            cmd += ["-movflags", "+faststart", str(final)]
            try:
                kw = {"creationflags": 0x08000000} if IS_WIN else {}
                r = subprocess.run(cmd, capture_output=True, timeout=900, **kw)
                ok = r.returncode == 0 and final.exists()
                if not ok:
                    log.error(f"ffmpeg falhou: {r.stderr.decode(errors='replace')[-400:]}")
            except Exception as e:
                log.error(f"Erro convertendo video: {e}")
            pcm.unlink(missing_ok=True)
        if ok:
            c["tmp"].unlink(missing_ok=True)
            arquivo = final.name
        else:
            alt = PASTA_GRAV / f"{nome}.avi"
            os.replace(c["tmp"], alt)
            arquivo = alt.name
        meta = {
            "nome": nome,
            "arquivo": arquivo,
            "foto": f"{nome}.jpg" if (PASTA_GRAV / f"{nome}.jpg").exists() else None,
            "inicio": c["inicio"],
            "duracao": round(dur, 1),
            "motivos": sorted(c["motivos"]),
            "tem_audio": bool(c["audio"]),
            "tamanho": (PASTA_GRAV / arquivo).stat().st_size,
        }
        (PASTA_GRAV / f"{nome}.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        log.info(f"Clipe salvo: {arquivo} ({meta['duracao']}s)")
        self.rodar_async(self.difundir({"tipo": "clipe", "clipe": meta}))
        if (self.cfg["telegram_enviar_video"] and self.cfg["telegram_token"] and self.cfg["telegram_chat_id"]
                and "manual" not in meta["motivos"] and meta["tamanho"] < 45 * 1024 * 1024 and arquivo.endswith(".mp4")):
            self.rodar_async(self.telegram_video(PASTA_GRAV / arquivo, meta))

    # ---- notificacoes
    async def difundir(self, ev):
        dados = json.dumps(ev, ensure_ascii=False)
        for ws in list(self.ws_eventos):
            try:
                await ws.send_str(dados)
            except Exception:
                self.ws_eventos.discard(ws)

    async def notificar(self, texto, foto=None):
        tarefas = []
        if self.cfg["telegram_token"] and self.cfg["telegram_chat_id"]:
            tarefas.append(self.telegram(texto, foto))
        if self.cfg["ntfy_topico"]:
            tarefas.append(self.ntfy(texto, foto))
        if tarefas:
            await asyncio.gather(*tarefas, return_exceptions=True)

    async def telegram(self, texto, foto=None):
        base = f"https://api.telegram.org/bot{self.cfg['telegram_token']}"
        if self.url_publica:
            texto += f"\n\nAo vivo: {self.url_publica}"
        try:
            if foto:
                form = FormData()
                form.add_field("chat_id", str(self.cfg["telegram_chat_id"]))
                form.add_field("caption", texto)
                form.add_field("photo", foto, filename="foto.jpg", content_type="image/jpeg")
                r = await self.http.post(f"{base}/sendPhoto", data=form)
            else:
                r = await self.http.post(f"{base}/sendMessage",
                                         json={"chat_id": self.cfg["telegram_chat_id"], "text": texto})
            if r.status != 200:
                log.warning(f"Telegram respondeu {r.status}: {(await r.text())[:200]}")
        except Exception as e:
            log.warning(f"Falha ao enviar Telegram: {e}")

    async def telegram_video(self, caminho, meta):
        base = f"https://api.telegram.org/bot{self.cfg['telegram_token']}"
        hora = dt.datetime.fromtimestamp(meta["inicio"]).strftime("%d/%m %H:%M:%S")
        try:
            with open(caminho, "rb") as f:
                form = FormData()
                form.add_field("chat_id", str(self.cfg["telegram_chat_id"]))
                form.add_field("caption", f"Gravacao de {hora} ({meta['duracao']:.0f}s)")
                form.add_field("supports_streaming", "true")
                form.add_field("video", f, filename=caminho.name, content_type="video/mp4")
                r = await self.http.post(f"{base}/sendVideo", data=form, timeout=ClientTimeout(total=300))
                if r.status != 200:
                    log.warning(f"Telegram (video) respondeu {r.status}")
        except Exception as e:
            log.warning(f"Falha ao enviar video no Telegram: {e}")

    async def ntfy(self, texto, foto=None):
        url = f"{self.cfg['ntfy_servidor'].rstrip('/')}/{self.cfg['ntfy_topico']}"

        def h(v):
            return "=?UTF-8?B?" + base64.b64encode(v.encode("utf-8")).decode() + "?="

        cab = {"Title": h(f"Camera {self.cfg['nome_camera']}"), "Priority": "high", "Tags": "rotating_light"}
        if self.url_publica:
            cab["Click"] = self.url_publica
        try:
            if foto:
                cab["Message"] = h(texto)
                cab["Filename"] = "foto.jpg"
                r = await self.http.put(url, data=foto, headers=cab)
            else:
                r = await self.http.post(url, data=texto.encode("utf-8"), headers=cab)
            if r.status >= 300:
                log.warning(f"ntfy respondeu {r.status}")
        except Exception as e:
            log.warning(f"Falha ao enviar ntfy: {e}")

    # ---- tarefas de fundo
    async def tunel(self):
        exe = achar_cloudflared()
        if not exe:
            log.warning("cloudflared nao encontrado: acesso remoto desativado (rode o instalador de novo).")
            return
        while True:
            log.info("Abrindo tunel seguro para acesso de qualquer lugar...")
            kw = {"creationflags": 0x08000000} if IS_WIN else {}
            try:
                proc = await asyncio.create_subprocess_exec(
                    exe, "tunnel", "--no-autoupdate", "--url", f"http://localhost:{self.cfg['porta']}",
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE, **kw)
            except Exception as e:
                log.error(f"Erro iniciando cloudflared: {e}")
                await asyncio.sleep(30)
                continue
            try:
                async for linha in proc.stderr:
                    m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", linha.decode(errors="replace"))
                    if m and m.group(0) != self.url_publica:
                        self.url_publica = m.group(0)
                        (BASE / "ENDERECO_ATUAL.txt").write_text(self.url_publica + "\n", encoding="utf-8")
                        log.info(f"ACESSO REMOTO: {self.url_publica}")
                        await self.notificar(f"Camera {self.cfg['nome_camera']} online.\n"
                                             f"Acesse de qualquer lugar: {self.url_publica}")
                await proc.wait()
            except asyncio.CancelledError:
                proc.kill()
                raise
            self.url_publica = None
            log.warning("Tunel caiu. Reabrindo em 10s...")
            await asyncio.sleep(10)

    async def limpeza(self):
        while True:
            try:
                await asyncio.get_running_loop().run_in_executor(None, self._limpar)
            except Exception:
                log.exception("Erro na limpeza")
            await asyncio.sleep(1800)

    def _limpar(self):
        metas = listar_gravacoes()
        limite_data = time.time() - self.cfg["dias_para_manter"] * 86400
        total = sum(m["tamanho"] for m in metas)
        limite_bytes = self.cfg["limite_gb"] * 1024 ** 3
        for m in reversed(metas):  # mais antigas primeiro
            if m["inicio"] < limite_data or total > limite_bytes:
                total -= m["tamanho"]
                apagar_gravacao(m["nome"])
                log.info(f"Limpeza automatica: apagado {m['nome']}")

    async def status_periodico(self):
        while True:
            await asyncio.sleep(2)
            if self.ws_eventos:
                await self.difundir(self.status())

    def status(self):
        uso = shutil.disk_usage(PASTA_GRAV)
        return {
            "tipo": "status",
            "camera": self.camera.status,
            "armado": self.cfg["armado"],
            "movimento": self.camera.movimento,
            "gravando": self.camera.gravando,
            "fps": round(self.camera.fps_real, 1),
            "nivel_audio": round(self.audio.nivel),
            "microfone": self.audio.entrada_ok,
            "altofalante": self.audio.saida_ok,
            "sensibilidade": self.cfg["sensibilidade"],
            "detectar_som": self.cfg["detectar_som"],
            "alarme_local": self.cfg["alarme_local_ao_detectar"],
            "disco_livre_gb": round(uso.free / 1024 ** 3, 1),
            "url_publica": self.url_publica,
            "nome": self.cfg["nome_camera"],
            "versao": VERSAO,
        }


# ---------------------------------------------------------------- gravacoes

NOME_OK = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}$")
ARQ_OK = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}\.(mp4|avi|jpg)$")


def listar_gravacoes():
    metas = []
    for p in PASTA_GRAV.glob("*.json"):
        try:
            metas.append(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            pass
    metas.sort(key=lambda m: m.get("inicio", 0), reverse=True)
    return metas


def apagar_gravacao(nome):
    if not NOME_OK.match(nome):
        return False
    for ext in (".mp4", ".avi", ".jpg", ".json"):
        (PASTA_GRAV / f"{nome}{ext}").unlink(missing_ok=True)
    return True


# ---------------------------------------------------------------- web

def token_sessao(cfg):
    return hmac.new(cfg["segredo"].encode(), ("sessao:" + cfg["senha"]).encode(), hashlib.sha256).hexdigest()


def ip_cliente(req):
    ip = req.remote or ""
    if ip in ("127.0.0.1", "::1"):
        ip = req.headers.get("CF-Connecting-IP", ip)
    return ip


ABERTAS = {"/login", "/manifest.json", "/icone.svg"}


def criar_app(central):
    cfg = central.cfg
    tentativas = {}

    @web.middleware
    async def seguranca(req, handler):
        if req.path not in ABERTAS:
            tok = req.cookies.get("cam_sessao", "")
            if not (cfg["senha"] and hmac.compare_digest(tok, token_sessao(cfg))):
                if req.path.startswith(("/api", "/ws", "/gravacoes", "/foto")):
                    raise web.HTTPUnauthorized()
                raise web.HTTPFound("/login")
        resp = await handler(req)
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        return resp

    async def pagina_login(req):
        return web.FileResponse(PASTA_WEB / "login.html")

    async def fazer_login(req):
        ip = ip_cliente(req)
        falhas, bloqueado_ate = tentativas.get(ip, (0, 0))
        if time.time() < bloqueado_ate:
            raise web.HTTPFound("/login?erro=bloqueado")
        dados = await req.post()
        senha = str(dados.get("senha", ""))
        if cfg["senha"] and hmac.compare_digest(senha.encode(), cfg["senha"].encode()):
            tentativas.pop(ip, None)
            resp = web.HTTPFound("/")
            https = req.secure or req.headers.get("X-Forwarded-Proto") == "https"
            resp.set_cookie("cam_sessao", token_sessao(cfg), max_age=30 * 86400, httponly=True,
                            samesite="Lax", secure=https)
            log.info(f"Login de {ip}")
            raise resp
        falhas += 1
        tentativas[ip] = (falhas, time.time() + 300 if falhas >= 5 else 0)
        log.warning(f"Senha errada de {ip} ({falhas}x)")
        await asyncio.sleep(1)
        raise web.HTTPFound("/login?erro=senha")

    async def sair(req):
        resp = web.HTTPFound("/login")
        resp.del_cookie("cam_sessao")
        raise resp

    async def painel(req):
        return web.FileResponse(PASTA_WEB / "painel.html", headers={"Cache-Control": "no-store"})

    async def estatico(req):
        nome = req.match_info["nome"]
        return web.FileResponse(PASTA_WEB / nome)

    async def foto(req):
        dados, _ = central.camera.jpeg("hd")
        if not dados:
            raise web.HTTPServiceUnavailable(text="Sem imagem")
        nome = dt.datetime.now().strftime("foto_%Y-%m-%d_%H-%M-%S.jpg")
        return web.Response(body=dados, content_type="image/jpeg",
                            headers={"Content-Disposition": f'attachment; filename="{nome}"',
                                     "Cache-Control": "no-store"})

    async def ws_video(req):
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=1 << 20)
        await ws.prepare(req)
        modo = "eco" if req.query.get("q") == "eco" else "hd"
        estado = {"modo": modo}

        async def receber():
            async for msg in ws:
                if msg.type == WSMsgType.TEXT and msg.data in ("hd", "eco"):
                    estado["modo"] = msg.data

        tarefa = asyncio.create_task(receber())
        ultimo = -1
        try:
            while not ws.closed:
                if central.camera.quadro_id != ultimo:
                    dados, qid = central.camera.jpeg(estado["modo"])
                    if dados:
                        ultimo = qid
                        await ws.send_bytes(dados)
                await asyncio.sleep(0.02)
        except (ConnectionResetError, RuntimeError):
            pass
        finally:
            tarefa.cancel()
        return ws

    async def ws_ouvir(req):
        ws = web.WebSocketResponse(heartbeat=20)
        await ws.prepare(req)
        if not central.audio.entrada_ok:
            await ws.close(message=b"sem microfone")
            return ws
        q = asyncio.Queue(maxsize=30)
        central.audio.ouvintes.add(q)

        async def receber():
            async for _ in ws:
                pass

        tarefa = asyncio.create_task(receber())
        try:
            while not ws.closed:
                try:
                    dados = await asyncio.wait_for(q.get(), 1.0)
                except asyncio.TimeoutError:
                    continue
                await ws.send_bytes(dados)
        except (ConnectionResetError, RuntimeError):
            pass
        finally:
            central.audio.ouvintes.discard(q)
            tarefa.cancel()
        return ws

    async def ws_falar(req):
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=1 << 20)
        await ws.prepare(req)
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                central.audio.tocar(msg.data)
        return ws

    async def ws_eventos(req):
        ws = web.WebSocketResponse(heartbeat=20)
        await ws.prepare(req)
        central.ws_eventos.add(ws)
        await ws.send_str(json.dumps(central.status(), ensure_ascii=False))
        await ws.send_str(json.dumps({"tipo": "historico", "itens": list(central.historico)}, ensure_ascii=False))
        try:
            async for _ in ws:
                pass
        finally:
            central.ws_eventos.discard(ws)
        return ws

    async def api_status(req):
        return web.json_response(central.status())

    async def api_gravacoes(req):
        return web.json_response(listar_gravacoes())

    async def api_apagar(req):
        if not apagar_gravacao(req.match_info["nome"]):
            raise web.HTTPBadRequest()
        return web.json_response({"ok": True})

    async def arquivo_gravacao(req):
        nome = req.match_info["arquivo"]
        if not ARQ_OK.match(nome):
            raise web.HTTPNotFound()
        p = PASTA_GRAV / nome
        if not p.exists():
            raise web.HTTPNotFound()
        cab = {"Cache-Control": "private, max-age=3600"}
        if req.query.get("baixar"):
            cab["Content-Disposition"] = f'attachment; filename="{nome}"'
        return web.FileResponse(p, headers=cab)

    async def api_controle(req):
        d = await req.json()
        mudou = False
        if "armado" in d:
            cfg["armado"] = bool(d["armado"])
            log.info("Deteccao " + ("ATIVADA" if cfg["armado"] else "DESATIVADA"))
            mudou = True
        if "sensibilidade" in d:
            cfg["sensibilidade"] = max(1, min(10, int(d["sensibilidade"])))
            mudou = True
        if "detectar_som" in d:
            cfg["detectar_som"] = bool(d["detectar_som"])
            mudou = True
        if "alarme_local" in d:
            cfg["alarme_local_ao_detectar"] = bool(d["alarme_local"])
            mudou = True
        if mudou:
            await asyncio.get_running_loop().run_in_executor(None, central.salvar)
            await central.difundir(central.status())
        return web.json_response(central.status())

    async def api_alarme(req):
        d = await req.json()
        if d.get("acao") == "parar":
            central.audio.parar_som()
            return web.json_response({"ok": True})
        ok = central.audio.alarme(int(d.get("segundos", 10)))
        log.info("Alarme acionado pelo painel")
        return web.json_response({"ok": ok})

    async def api_gravar(req):
        central.camera.disparar("manual")
        return web.json_response({"ok": True})

    async def api_testar_alerta(req):
        dados, _ = central.camera.jpeg("hd")
        await central.notificar(f"Teste de alerta da camera {cfg['nome_camera']}.", dados)
        return web.json_response({"ok": True, "telegram": bool(cfg["telegram_token"] and cfg["telegram_chat_id"]),
                                  "ntfy": bool(cfg["ntfy_topico"])})

    app = web.Application(middlewares=[seguranca], client_max_size=2 * 1024 * 1024)
    app.router.add_get("/login", pagina_login)
    app.router.add_post("/login", fazer_login)
    app.router.add_get("/sair", sair)
    app.router.add_get("/", painel)
    app.router.add_get("/{nome:(manifest\\.json|icone\\.svg)}", estatico)
    app.router.add_get("/foto.jpg", foto)
    app.router.add_get("/ws/video", ws_video)
    app.router.add_get("/ws/ouvir", ws_ouvir)
    app.router.add_get("/ws/falar", ws_falar)
    app.router.add_get("/ws/eventos", ws_eventos)
    app.router.add_get("/api/status", api_status)
    app.router.add_get("/api/gravacoes", api_gravacoes)
    app.router.add_delete("/api/gravacoes/{nome}", api_apagar)
    app.router.add_post("/api/controle", api_controle)
    app.router.add_post("/api/alarme", api_alarme)
    app.router.add_post("/api/gravar", api_gravar)
    app.router.add_post("/api/testar-alerta", api_testar_alerta)
    app.router.add_get("/gravacoes/{arquivo}", arquivo_gravacao)

    async def ao_iniciar(app):
        central.loop = asyncio.get_running_loop()
        central.http = ClientSession(timeout=ClientTimeout(total=60))
        central.audio.iniciar()
        central.camera.start()
        app["tarefas"] = [asyncio.create_task(central.limpeza()),
                          asyncio.create_task(central.status_periodico())]
        if cfg["tunel_cloudflare"]:
            app["tarefas"].append(asyncio.create_task(central.tunel()))

    async def ao_fechar(app):
        for t in app["tarefas"]:
            t.cancel()
        central.camera.rodando = False
        await asyncio.get_running_loop().run_in_executor(None, central.camera.join, 5)
        central.audio.parar()
        await asyncio.sleep(0.5)
        await central.http.close()

    app.on_startup.append(ao_iniciar)
    app.on_cleanup.append(ao_fechar)
    return app


# ---------------------------------------------------------------- utilidades de linha de comando

def impedir_suspensao():
    if IS_WIN:
        try:
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
            log.info("Suspensao automatica do Windows bloqueada enquanto a camera roda.")
        except Exception:
            pass
    elif IS_MAC:
        try:
            subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
            log.info("Suspensao automatica do Mac bloqueada enquanto a camera roda.")
        except Exception:
            pass


def listar_cameras(maximo=6):
    achadas = []
    for i in range(maximo):
        cap = cv2.VideoCapture(i, cv2.CAP_DSHOW) if IS_WIN else cv2.VideoCapture(i)
        if cap.isOpened():
            ok, q = cap.read()
            if ok and q is not None:
                achadas.append((i, q.shape[1], q.shape[0]))
        cap.release()
    return achadas


def perguntar(texto, padrao=""):
    extra = f" [{padrao}]" if padrao not in ("", None) else ""
    r = input(f"{texto}{extra}: ").strip()
    return r if r else padrao


def assistente():
    cfg = carregar_config()
    print("\n=== Configuracao da Camera de Seguranca ===\n")
    cfg["nome_camera"] = perguntar("Nome da camera (ex: Sala, Casa)", cfg["nome_camera"])

    while True:
        s = perguntar("Senha para acessar o painel (minimo 6 caracteres)",
                      "(manter atual)" if cfg["senha"] else "")
        if s == "(manter atual)":
            break
        if len(s) >= 6:
            cfg["senha"] = s
            break
        print("  Senha muito curta.")

    print("\nProcurando cameras...")
    cams = listar_cameras()
    if cams:
        for i, w, h in cams:
            print(f"  Camera {i}: {w}x{h}")
        if len(cams) > 1:
            print("  (A webcam USB normalmente e a 1 em notebooks; a 0 costuma ser a interna.)")
        cfg["camera_indice"] = int(perguntar("Numero da camera a usar", str(cams[-1][0] if len(cams) > 1 else cams[0][0])))
    else:
        print("  Nenhuma camera encontrada agora. Conecte a webcam e rode o configurador de novo.")

    print("\n--- Alertas no celular pelo Telegram (recomendado, gratis) ---")
    print("1. No Telegram, abra o @BotFather, envie /newbot e siga os passos.")
    print("2. Ele vai te dar um TOKEN parecido com 123456:ABC-xyz...")
    tok = perguntar("Cole o token aqui (Enter para pular)", cfg["telegram_token"])
    if tok:
        cfg["telegram_token"] = tok
        print("3. Agora abra o seu bot no Telegram e envie qualquer mensagem (ex: oi).")
        input("   Depois de enviar, aperte Enter aqui...")
        chat = descobrir_chat_id(tok)
        if chat:
            cfg["telegram_chat_id"] = str(chat)
            print(f"   Conectado! (chat {chat})")
            try:
                dados = urllib.parse.urlencode({"chat_id": chat, "text": "Camera conectada! Voce vai receber os alertas aqui."}).encode()
                urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/sendMessage", data=dados, timeout=15)
            except Exception:
                pass
        else:
            print("   Nao encontrei sua mensagem. Rode o configurador de novo depois de mandar mensagem ao bot.")

    print("\n--- Alertas pelo app ntfy (opcional, alternativa ao Telegram) ---")
    print("Instale o app 'ntfy' no celular e assine um topico com nome dificil de adivinhar.")
    sugestao = cfg["ntfy_topico"] or f"camera-{secrets.token_hex(5)}"
    t = perguntar(f"Nome do topico (Enter = nao usar, ou digite s para usar '{sugestao}')", "")
    if t.lower() == "s":
        cfg["ntfy_topico"] = sugestao
    elif t:
        cfg["ntfy_topico"] = t
    if cfg["ntfy_topico"]:
        print(f"   No app ntfy, assine o topico: {cfg['ntfy_topico']}")

    salvar_config(cfg)
    print("\nConfiguracao salva em config.json. Para mudar detalhes avancados, edite esse arquivo.\n")


def descobrir_chat_id(token):
    try:
        with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/getUpdates", timeout=20) as r:
            dados = json.loads(r.read().decode())
        for u in reversed(dados.get("result", [])):
            msg = u.get("message") or u.get("channel_post") or {}
            if msg.get("chat", {}).get("id"):
                return msg["chat"]["id"]
    except Exception as e:
        print(f"   Erro falando com o Telegram: {e}")
    return None


def main():
    if "--configurar" in sys.argv:
        assistente()
        return
    if "--cameras" in sys.argv:
        for i, w, h in listar_cameras():
            print(f"Camera {i}: {w}x{h}")
        return

    configurar_log()
    cfg = carregar_config()
    if not cfg["senha"]:
        print("Nenhuma senha configurada. Abrindo o configurador...\n")
        assistente()
        cfg = carregar_config()
    # limpa arquivos temporarios de uma execucao interrompida
    for p in PASTA_GRAV.glob(".*.avi"):
        p.unlink(missing_ok=True)
    for p in PASTA_GRAV.glob(".*.pcm"):
        p.unlink(missing_ok=True)

    central = Central(cfg)
    if not central.ffmpeg:
        log.warning("ffmpeg nao encontrado: os videos ficarao em .avi (sem som e sem tocar no navegador).")
    if cfg["impedir_suspensao"]:
        impedir_suspensao()
    log.info(f"Camera de Seguranca {VERSAO}")
    log.info(f"Painel neste computador: http://localhost:{cfg['porta']}")
    web.run_app(criar_app(central), host="0.0.0.0", port=cfg["porta"], print=None,
                access_log=None, handle_signals=True)


if __name__ == "__main__":
    main()
