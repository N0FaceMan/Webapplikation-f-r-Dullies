echo "# Webapplikation-f-r-Dullies" >> README.md
git init
git add README.md
git commit -m "first commit"
git branch -M main
git remote add origin https://github.com/N0FaceMan/Webapplikation-f-r-Dullies.git
git push -u origin main

## Reddit-Suche einrichten

Die Dashboard-Suche verwendet den genehmigten Reddit-Data-API-Zugang ohne
Verknüpfung eines persönlichen Kontos.

1. Bei Reddit einen nichtkommerziellen Data-API-Zugang beantragen und eine App registrieren.
2. `.env.example` als `.env` kopieren.
3. `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET` und `REDDIT_USER_AGENT` ergänzen.
4. `python server.py` neu starten.

Die Datei `.env` wird von Git ignoriert und darf nicht veröffentlicht werden.

## Lokale Seiten

- Dashboard: `http://127.0.0.1:8000/`
- Bewerbungsformular: `http://127.0.0.1:8000/formular`

Das Bewerbungsformular sendet an `POST /api/applications`. Der Endpoint prüft
Herkunft, Einmal-Token, Ausfüllzeit, Honeypot, Ratenlimit, alle erlaubten Felder
und die PDF-Signatur serverseitig. Erst danach werden die bereinigten Felder und
das geprüfte PDF an die in `.env` hinterlegte `APPLICATION_WEBHOOK_URL`
weitergeleitet. Erlaubt sind ausschliesslich HTTPS-URLs von `webhook.site` mit
einer gültigen UUID; damit kann die Konfiguration nicht für beliebige interne
Netzwerkaufrufe missbraucht werden.

Webhook.site ist nur für Testdaten vorgesehen. Die kostenlose URL ist öffentlich,
läuft nach einer begrenzten Zeit ab und darf keine echten Bewerberdaten erhalten.
