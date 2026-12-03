# Câmera de Segurança Caseira

Transforma sua webcam em uma câmera de segurança que você acompanha pelo celular, de qualquer lugar do mundo.

## O que ela faz

- **Vídeo ao vivo** pelo navegador do celular ou de outro computador, com data e hora na imagem
- **Ouvir o ambiente** (som do microfone do computador)
- **Falar pelo alto-falante** do computador (botão Falar)
- **Sirene** que você dispara pelo celular, ou automática ao detectar movimento
- **Detecção de movimento** com sensibilidade ajustável (e detecção de barulho, opcional)
- **Grava só quando há movimento**, já incluindo 3 segundos antes do evento, com som
- **Alerta no celular** com foto do momento (Telegram e/ou app ntfy) e, no Telegram, o vídeo do clipe
- **Painel de gravações**: filtrar por dia e tipo, assistir, passar para a próxima, baixar e apagar
- Botão **Foto** (baixa a imagem atual) e botão **Gravar** (gravação manual)
- Apaga gravações antigas sozinha (padrão: 15 dias ou 20 GB)
- Protegido por senha, impede o computador de entrar em suspensão e reinicia sozinho se cair

## Instalação no Windows (passo a passo)

1. Extraia o arquivo `.zip` numa pasta fixa, por exemplo `C:\Camera`.
2. Conecte a webcam.
3. Dê dois cliques em **`instalar.bat`**.
   - Se o Windows mostrar "O Windows protegeu o computador", clique em *Mais informações* e *Executar assim mesmo*.
   - Se não tiver Python, ele instala sozinho. Depois feche e rode o `instalar.bat` de novo.
4. O configurador vai pedir:
   - **Nome da câmera** e **senha** do painel
   - **Qual câmera usar** (em notebook, a webcam USB costuma ser a número 1)
   - **Telegram** (recomendado): no Telegram, fale com **@BotFather**, mande `/newbot`, escolha um nome, copie o token e cole. Depois mande um "oi" para o seu bot e aperte Enter.
   - **ntfy** (opcional): alternativa ao Telegram. Instale o app *ntfy* e assine o tópico que aparecer.
5. Responda **s** para iniciar junto com o Windows (recomendado: se faltar luz, ela volta sozinha).
6. Pronto. Vai aparecer o atalho **Câmera de Segurança** na Área de Trabalho.

> Quando a câmera liga, você recebe no Telegram/ntfy a mensagem **"Câmera online"** com o link de acesso. Abra esse link no celular e entre com sua senha. O link também fica salvo no arquivo `ENDERECO_ATUAL.txt`.

**Dica:** no celular, use "Adicionar à tela inicial" para virar um app.

## Mac e Linux

```bash
chmod +x instalar.sh && ./instalar.sh
```
No Linux, para ter som: `sudo apt install libportaudio2`.

## Antes de viajar (checklist)

- [ ] Energia: em Configurações > Sistema > Energia, coloque suspensão em **Nunca** (o programa já bloqueia, mas por garantia). A tela pode desligar normalmente. Em notebook, deixe **na tomada** e em "Ao fechar a tampa: não fazer nada".
- [ ] Desative reinício automático do Windows Update no período (Configurações > Windows Update > Pausar atualizações).
- [ ] Confirme que o início automático está ligado: reinicie o PC uma vez e veja se chega a mensagem "Câmera online".
- [ ] Teste pelo celular **usando os dados móveis (Wi-Fi desligado)**: vídeo, Ouvir, Falar e o botão **Testar** alertas.
- [ ] Ajuste a **sensibilidade**: deixe a câmera rodando um tempo. Se gravar à toa (sol na janela, cortina, pet), diminua.
- [ ] Posicione a câmera sem pegar janela de frente (luz forte confunde a detecção).

## Uso no dia a dia

| Botão | O que faz |
|---|---|
| Ouvir | Liga o som do ambiente no seu celular |
| Falar | Sua voz sai no alto-falante do computador (toque de novo para parar) |
| Alarme | Toca uma sirene por 15 segundos (toque de novo para parar) |
| Foto | Baixa a imagem atual |
| Gravar | Grava agora, mesmo com a detecção desligada |
| HD / Economia | Economia reduz a imagem para gastar menos internet do celular |
| Detecção ativada | Liga e desliga gravação e alertas por movimento |

As gravações ficam na pasta `gravacoes` (vídeo `.mp4`, foto `.jpg`). Você também pode copiar essa pasta direto do computador.

## Configurações avançadas (`config.json`)

Rode `configurar.bat` para refazer o básico. Para o resto, edite o `config.json` com o Bloco de Notas e reinicie:

| Opção | Padrão | Para que serve |
|---|---|---|
| `largura` / `altura` / `fps` | 1280 / 720 / 15 | Resolução e quadros por segundo |
| `girar_imagem` | 0 | 90, 180 ou 270 se a câmera estiver virada |
| `segundos_pre_movimento` | 3 | Quanto grava antes do movimento |
| `segundos_pos_movimento` | 10 | Quanto continua gravando depois que parou |
| `duracao_maxima_clipe` | 180 | Divide clipes longos (segundos) |
| `intervalo_alertas_segundos` | 60 | Tempo mínimo entre alertas no celular |
| `dias_para_manter` / `limite_gb` | 15 / 20 | Limpeza automática |
| `limiar_som` | 2500 | Volume que conta como barulho |
| `telegram_enviar_video` | true | Envia o vídeo do clipe no Telegram |
| `camera_indice` | 0 | Número da câmera ou endereço de câmera IP (`rtsp://...`) |
| `porta` | 8080 | Porta do painel |

## Acesso remoto: como funciona e alternativa

O programa usa um **túnel seguro gratuito da Cloudflare** (https), sem precisar mexer no roteador. O endereço muda quando o programa reinicia, mas ele sempre te manda o novo pelo Telegram/ntfy.

Se quiser um endereço fixo, instale o **Tailscale** (gratuito) no computador e no celular, entre com a mesma conta e acesse `http://NOME-DO-PC:8080`. Obs.: no Tailscale sem https, o botão Falar pode ser bloqueado pelo navegador; os demais funcionam.

## Problemas comuns

- **"câmera não encontrada"**: outro programa (Zoom, Teams, Câmera do Windows) está usando a webcam. Feche-o. Ou rode `configurar.bat` e escolha outro número.
- **Sem som**: em Configurações > Privacidade > Microfone, permita apps da área de trabalho.
- **Não chega alerta**: no painel, clique em *Testar*. Confira se você mandou mensagem para o bot antes de configurar.
- **Gravando demais**: diminua a sensibilidade ou aumente `quadros_confirmacao` no `config.json`.
- O histórico detalhado fica em `camera.log`.

## Segurança

- Use uma senha forte. Após 5 senhas erradas, o acesso daquele endereço fica bloqueado por 5 minutos.
- Não compartilhe o link + senha. Para trocar a senha, rode `configurar.bat` (todos os aparelhos serão desconectados).
- Lembre que gravar áudio e vídeo de outras pessoas (visitas, diaristas) sem avisá-las pode ser ilegal. Avise quem frequenta o local.
