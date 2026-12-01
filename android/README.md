# Teo Android

Client Android nativo per Teo. Permette di scattare o selezionare foto e PDF degli appunti, caricarli sul server unificato Teo e salvare le note generate da Vision nel vault Obsidian e nel database del corso.

Versione: **1.0.0**

## Build

Requisiti:
- JDK 17
- Android SDK 35
- Build Tools 35.0.0
- Gradle wrapper incluso

```bash
cd Teo/android
# Creare local.properties con sdk.dir=/percorso/android-sdk se non si usa Android Studio
./gradlew assembleDebug
```

APK:

```text
app/build/outputs/apk/release/app-release.apk
```

Installazione:

```bash
adb install -r app/build/outputs/apk/release/app-release.apk
```

## Configurazione

1. Avviare il server unificato Teo (`0.0.0.0:8765`).
2. Aprire l’app e impostare l’URL:
   - emulatore: `http://10.0.2.2:8765`;
   - telefono reale: `http://IP_LAN_DEL_SERVER:8765`.
3. Se il backend ha `APP_PASSWORD`, inserire la password.
4. Selezionare una o più foto e/o PDF dal selettore file oppure scattare una foto con la fotocamera.
5. Scegliere un corso dal menu (oppure crearne uno nuovo con **+ Corso**) e, facoltativamente, una lezione specifica.
6. La data della lezione è opzionale.
7. Compilare gli altri metadati e premere **Metti in coda**.
8. Le foto vengono compresse; i PDF vengono conservati e caricati automaticamente appena il server è raggiungibile.
9. Aprire il job dallo storico, controllare o modificare il Markdown (anche multi-nota) e premere **Salva nel vault**.

## Sicurezza di rete

L'app legge l'SSID del Wi-Fi corrente e contatta il backend solo se la rete è stata autorizzata, se è attiva una VPN o se si usa un emulatore locale. Su Wi-Fi pubblici o reti sconosciute la coda locale resta sospesa e non viene inviato alcun dato.

- tema chiaro, scuro o automatico;
- modalità compatibilità rete locale con avviso di sicurezza;
- test connessione server dalle impostazioni;
- certificate pin TLS opzionale;
- test unitari JVM e smoke test inclusi;
- tab Carica, Coda, Attività e Impostazioni.

Su Android 17 è inoltre necessario concedere il permesso **Rete locale** (`ACCESS_LOCAL_NETWORK`). Senza questo permesso qualsiasi connessione a `192.168.x.x` viene bloccata dal sistema.

## Sicurezza

- Nessuna chiave API esterna è presente nell’APK.
- Il backend Teo è l’unico a eseguire l’analisi Vision tramite `agy`.
- L’HTTP in chiaro è abilitato solo per facilitare lo sviluppo locale; in produzione usare HTTPS o VPN.
- Le credenziali di sessione (`teo_session`) sono conservate nelle preferenze private dell’app.
