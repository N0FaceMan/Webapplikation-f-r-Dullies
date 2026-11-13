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
