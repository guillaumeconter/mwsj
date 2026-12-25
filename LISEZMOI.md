# MWSJ

## Lancer
    python3 server.py            # sur le Mac : http://localhost:8000
    python3 server.py --wifi     # aussi sur le téléphone (même Wi-Fi), adresse affichée au lancement

Sur iPhone : ouvrir l'adresse dans Safari, Partager, « Sur l'écran d'accueil ».

## Version en ligne (sans le Mac)
`.github/workflows/mwsj.yml` demande à GitHub de refaire la revue toutes les heures et de la publier.
Le dépôt et le site sont publics. GitHub suspend cette tâche après 60 jours sans modification du dépôt :
il suffit de la réactiver dans l'onglet Actions.

## Cette semaine
Les infos les plus importantes des 7 derniers jours glissants (`WEEK`, `WEEK_QUOTAS` dans `server.py`), classées
selon le deal, son montant et le nombre d'articles. Les flux oublient vite : chaque heure, GitHub relit `archive.json`
sur le site, y ajoute les nouveautés et retire ce qui a plus de 10 jours. Lancé sur le Mac, l'onglet ne montre
que ce que les flux contiennent encore.

## Fichiers
- `server.py` : sources (`FEEDS`), nombre de cartes par rubrique (`QUOTAS`), tri et regroupement des articles.
- `cours.py` : rappels de cours et points TS. À compléter avec tes propres cours.
- `index.html` : l'écran. Les polices viennent de Google Fonts ; sans connexion, celles du téléphone les remplacent.

Likes, dossiers et dernière revue sont gardés dans le navigateur du téléphone : effacer ses données les supprime.

## Fiche rédigée par IA (facultatif, payant)
Le bouton n'apparaît que si la bibliothèque est installée :

    python3 -m venv .venv
    .venv/bin/pip install anthropic
    ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
    .venv/bin/python server.py --wifi

Modèle : `claude-opus-5-6` (ligne `MODEL`). Chaque fiche est gardée dans `fiches.json`.
Attention : le FT interdit d'utiliser ses contenus avec une IA (voir https://www.ft.com/robots.txt).
