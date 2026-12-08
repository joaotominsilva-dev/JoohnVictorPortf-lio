#!/usr/bin/env bash
# Compila o APK sem Gradle. Requer (Ubuntu): aapt apksigner zipalign android-sdk-platform-23 dalvik-exchange
set -euo pipefail
cd "$(dirname "$0")"
SDK_JAR=/usr/lib/android-sdk/platforms/android-23/android.jar
[ -f "$SDK_JAR" ] || SDK_JAR=$(ls /usr/lib/android-sdk/platforms/*/android.jar | head -1)
B=build; rm -rf $B; mkdir -p $B/gen $B/obj $B/assets dist
cp web/index.html web/piano.js $B/assets/
aapt package -f -m -J $B/gen -M android/AndroidManifest.xml -S android/res -A $B/assets -I "$SDK_JAR" -0 arsc -F $B/app.unsigned.apk
javac --release 8 -nowarn -d $B/obj -classpath "$SDK_JAR" $(find android/src $B/gen -name '*.java') 2>&1 | grep -v "warning" || true
dalvik-exchange --dex --output=$B/classes.dex $B/obj
(cd $B && aapt add app.unsigned.apk classes.dex >/dev/null)
zipalign -f -p 4 $B/app.unsigned.apk $B/app.aligned.apk
KS=${KEYSTORE:-$HOME/.acordes16.keystore}
[ -f "$KS" ] || keytool -genkeypair -keystore "$KS" -alias acordes16 -keyalg RSA -keysize 2048 -validity 10000 \
  -storepass acordes16 -keypass acordes16 -dname "CN=Acordes16" >/dev/null 2>&1
apksigner sign --ks "$KS" --ks-key-alias acordes16 --ks-pass pass:acordes16 --key-pass pass:acordes16 \
  --out dist/Acordes16BIT.apk $B/app.aligned.apk
apksigner verify --print-certs dist/Acordes16BIT.apk | head -1
ls -la dist/Acordes16BIT.apk
