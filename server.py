"""MWSJ : revue de presse M&A à partir des flux RSS des journaux.

    python3 server.py          -> visible seulement sur cet ordinateur
    python3 server.py --wifi   -> visible aussi par le téléphone sur le même Wi-Fi
    python3 server.py --export site  -> fabrique la version en ligne dans le dossier « site »
"""
import html
import importlib.util
import json
import math
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cours import rappels

PORT = 8000
CACHE_SECONDS = 600
HERE = Path(__file__).parent
FICHES = HERE / "fiches.json"
MODEL = "claude-opus-5-6"

FT = "https://www.ft.com/{}?format=rss"
LM = "https://www.lemonde.fr/{}/rss_full.xml"
FIG = "https://www.lefigaro.fr/rss/figaro_{}.xml"

# (journal, rubrique, flux). Rubrique « auto » : journal généraliste, chaque
# article est classé d'après ses mots, et écarté s'il n'est pas dans le sujet.
FEEDS = [
    ("Financial Times", "Deals", FT.format("mergers-acquisitions")),
    ("Financial Times", "Deals", FT.format("due-diligence")),
    ("Financial Times", "Private equity", FT.format("private-equity")),
    ("Financial Times", "TS et audit", FT.format("accountancy")),
    ("Financial Times", "Macro", FT.format("central-banks")),
    ("Financial Times", "Macro", FT.format("global-economy")),
    ("BCE", "Macro", "https://www.ecb.europa.eu/rss/press.html"),
    ("Le Monde", "auto", LM.format("entreprises")),
    ("Le Monde", "auto", LM.format("economie-francaise")),
    ("Le Monde", "auto", LM.format("economie-mondiale")),
    ("Le Monde", "auto", LM.format("economie")),
    ("Le Figaro", "auto", FIG.format("societes")),
    ("Le Figaro", "auto", FIG.format("economie")),
    ("BFM Business", "auto", "https://www.bfmtv.com/rss/economie/entreprises/"),
    ("BBC", "auto", "https://feeds.bbci.co.uk/news/business/rss.xml"),
]
# Nombre de cartes par rubrique dans la revue du jour, et âge maximum en jours.
QUOTAS = {"Deals": 10, "Private equity": 3, "Macro": 4, "TS et audit": 1, "France": 2}
MAX_AGE = {"Deals": 10, "Private equity": 20, "Macro": 5, "TS et audit": 30, "France": 3}
# « Cette semaine » : les 7 derniers jours glissants, avec un maximum de cartes par rubrique.
WEEK = 7
WEEK_QUOTAS = {"Deals": 8, "Private equity": 2, "Macro": 4, "TS et audit": 1, "France": 2}
ARCHIVE_DAYS = 10  # les flux oublient vite : on garde nous-mêmes les articles plus longtemps
SUBSCRIBED = ("Financial Times", "Le Monde")

DEAL = re.compile(
    r"takeover|\bacqui(?:re|res|red|sition|sitions)\b|\bmerge[rsd]?\b|\bmergers\b|buyout|buys? |bought out|"
    r"\bbids?\b|\bstake\b|spin(?:ning|s)? (?:off|out)|carve-?out|\bipos?\b|dealmaking|counter-?offer|"
    r"explores (?:sale|selling)|debt restructuring|\bopa\b|offre publique|\brachats? (?:de|du|par|à)\b|\brach[eè]te|"
    r"fusions? (?:et|de|avec|entre|des)\b|fusionne|fusions-acquisitions|prise de contrôle|prendre le contrôle|"
    r"biggest deal|merger talks|retrait de la cote|entrée au capital|introduction en bourse|\blbo\b|\brepreneurs?\b", re.I)
MACRO = re.compile(
    r"\bfed\b|\becb\b|\bbce\b|central bank|banques? centrales?|bank of (?:england|japan)|interest rate|rate rise|"
    r"taux d.intérêt|monetary|monétaire|inflation|\bgdp\b|\bpib\b|croissance économique|recession|récession|"
    r"treasur(?:y|ies)|bond market|dette (?:publique|française)|tariff|droits de douane|trade (?:truce|war)|"
    r"export (?:curb|control)|debt crisis|\beuro\b|\bdollar\b|economic progress|stocks?\b", re.I)
BUSINESS = re.compile(
    r"entreprise|groupe|industri|usine|investiss|budget|emploi|salari|fiscal|souveraineté|bourse|cac 40|"
    r"\bpdg\b|filiale|chiffre d.affaires|bénéfice|grand magasin|liquidation|redressement", re.I)
ABROAD = re.compile(
    r"suisse|trump|etats-unis|états-unis|américain|spacex|nvidia|chin(?:e|ois)|bitcoin|allemagne|colis|condamn", re.I)
RATES = re.compile(
    r"\bfed\b|\becb\b|\bbce\b|bank of|central bank|banques? centrales?|inflation|rates?\b|monetary|monétaire|"
    r"taux|debt crisis|dette|\bgdp\b|\bpib\b|\beuro\b", re.I)
# Sujets macro que plusieurs journaux couvrent le même jour, en anglais et en français.
SUBJECTS = [re.compile(p, re.I) for p in (
    r"trade truce|trêve", r"chip.*export|export.*(?:chip|puces)|chipmakers|puces.*export|nvidia in china")]
NOISE = re.compile(
    r"^firstft|^hark|ft film|podcast|quiz|crossword|newsletter|horoscope|harry potter|ligue 1|recette|"
    r"^vid[ée]o|en direct|noël|christmas|perturbations", re.I)
MONEY = re.compile(
    r"[£$€]\s?\d+(?:[.,]\d+)?\s?(?:bn|mn|tn|billion|million)\b|"
    r"\d+(?:[.,]\d+)?\s(?:milliards?|millions?)\s(?:d.euros|de dollars|de livres(?: sterling)?)", re.I)
# Noms trop fréquents pour prouver que deux articles parlent du même deal.
COMMON = set("""wall street donald trump united states etats-unis états-unis white house new york hong kong
private equity goldman sachs morgan stanley blackstone apollo kkr cvc bain advent carlyle eqt ardian cinven
london londres paris france french uk us eu europe european china chine chinese germany german allemagne japan
british american britain washington brussels bruxelles ftse nasdaq bank fed ecb bce ceo ipo opa ai ia ft the
le la les un une des son sa ses pourquoi comment how why what is are après avec dans pour investors
group groupe company""".split()) | {
    "wall street", "donald trump", "united states", "white house", "new york", "hong kong", "private equity",
    "goldman sachs", "morgan stanley", "warren buffett", "union européenne", "commission européenne",
    "bank of england", "jerome powell", "emmanuel macron", "big four"}

_cache = {}


def certificates():
    """Python installé depuis python.org ne lit pas les certificats du Mac : on les lui donne."""
    context = ssl.create_default_context()
    keychain = "/System/Library/Keychains/SystemRootCertificates.keychain"
    if Path(keychain).exists():
        found = subprocess.run(["security", "find-certificate", "-a", "-p", keychain],
                               capture_output=True, text=True)
        if found.stdout:
            context.load_verify_locations(cadata=found.stdout)
    return context


_ssl = certificates()
_lock = threading.Lock()


def clean(text, limit=320):
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0] + "…"


def web_url(url):
    url = (url or "").strip()
    return url if url.startswith(("https://", "http://")) else ""


def image_of(item):
    """La plus grande image proposée par le flux."""
    best, width = "", -1
    for el in item.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag not in ("content", "thumbnail", "enclosure") or not web_url(el.get("url")):
            continue
        if el.get("type", "image").split("/")[0] != "image" or el.get("medium", "image") != "image":
            continue
        size = int(el.get("width")) if (el.get("width") or "").isdigit() else 0
        if size > width:
            best, width = web_url(el.get("url")), size
    # Les flux annoncent de petites vignettes (ou d'énormes images) : on demande une taille adaptée au téléphone.
    best = re.sub(r"(ichef\.bbci\.co\.uk/ace/standard)/\d+/", r"\1/1024/", best)
    best = re.sub(r"(img\.lemde\.fr/.+)/644/322/", r"\1/1280/640/", best)
    return re.sub(r"(i\.f1g\.fr/media/cms)/3000x\d+_crop/", r"\1/1200x800_crop/", best)


def timestamp(value):
    try:
        return parsedate_to_datetime(value).timestamp()
    except (TypeError, ValueError):
        return 0


def fetch(feed):
    source, topic, url = feed
    cached = _cache.get(url)
    if cached and time.time() - cached[0] < CACHE_SECONDS:
        return cached[1]
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (RSS reader)"})
        with urllib.request.urlopen(request, timeout=10, context=_ssl) as response:
            root = ET.fromstring(response.read())
    except Exception as error:
        print(f"Flux indisponible {source} / {topic} : {error}")
        return cached[1] if cached else []
    articles = []
    for item in root.iter("item"):
        article = {
            "source": source,
            "topic": topic,
            "title": clean(item.findtext("title"), 200),
            "summary": clean(item.findtext("description")),
            "link": web_url(item.findtext("link")),
            "image": image_of(item),
            "date": timestamp(item.findtext("pubDate")),
        }
        if article["title"] and article["link"]:
            articles.append(article)
    _cache[url] = (time.time(), articles)
    return articles


def classify(article):
    """Rubrique d'un article, ou None s'il est hors sujet."""
    title, text = article["title"], f"{article['title']} {article['summary']}"
    if NOISE.search(title):
        return None
    topic = article["topic"]
    if topic == "Macro":
        return topic if article["source"] == "BCE" or MACRO.search(text) else None
    if topic != "auto":
        return topic
    if DEAL.search(title):
        return "Deals"
    if MACRO.search(title):
        return "Macro"
    if article["source"] == "Le Monde" and BUSINESS.search(text) and not ABROAD.search(title):
        return "France"
    return None


def names(article):
    """Noms propres du titre et du résumé, pour reconnaître un même deal."""
    word = r"[A-ZÀ-Þ][\w&’'-]*"
    clean_text = lambda t: re.sub(r"[’']s\b", "", t)
    phrases = {p.lower() for p in re.findall(rf"{word}(?: {word})+", clean_text(article["title"] + " . " + article["summary"]))}
    singles = {w.lower() for w in re.findall(rf"\b{word}", clean_text(article["title"])) if len(w) > 3}
    return phrases - COMMON, singles - COMMON


def same_story(a, b):
    if abs(a["date"] - b["date"]) > 15 * 86400:
        return False
    shared_phrases, shared_singles = a["_names"][0] & b["_names"][0], a["_names"][1] & b["_names"][1]
    if any(not set(p.split()) <= COMMON for p in shared_phrases):
        return True
    return bool(shared_singles) and all(DEAL.search(f"{x['title']} {x['summary']}") for x in (a, b))


def same_subject(a, b):
    return abs(a["date"] - b["date"]) < 3 * 86400 and any(
        s.search(a["title"]) and s.search(b["title"]) for s in SUBJECTS)


def group(articles):
    """Rassemble les articles sur un même deal. Entrée triée du plus récent au plus ancien."""
    stories = []
    for article in articles:
        home = None
        if article["topic"] in ("Deals", "Private equity"):
            home = next((s for s in stories if s[0]["topic"] in ("Deals", "Private equity")
                         and any(same_story(article, other) for other in s)), None)
        elif article["topic"] == "Macro":
            home = next((s for s in stories if s[0]["topic"] == "Macro"
                         and any(same_subject(article, other) for other in s)), None)
        if home:
            home.append(article)
        else:
            stories.append([article])
    return stories


def size(amount):
    """Taille d'une opération, de 0 (inconnue) à 3 (10 milliards et plus)."""
    number = re.search(r"\d+(?:[.,]\d+)?", amount)
    if not number:
        return 0
    unit = 1e6 if "tn" in amount else 1000 if re.search(r"bn|billion|milliard", amount, re.I) else 1
    millions = float(number.group(0).replace(",", ".")) * unit
    return max(0, min(3, math.log10(max(millions, 1)) - 1))


def card(story):
    newest = story[0]["date"]
    # Une carte s'ouvre de préférence sur un journal auquel l'utilisateur est abonné.
    lead = next((a for a in story if a["source"] in SUBSCRIBED and newest - a["date"] < 2 * 86400), story[0])
    photo = lead if lead["image"] else next((a for a in story if a["image"]), None)
    text = f"{lead['title']} {lead['summary']}"
    amount = MONEY.search(text)
    result = {key: lead[key] for key in ("source", "topic", "title", "summary", "link", "date")}
    result.update(
        image=photo["image"] if photo else "",
        credit=photo["source"] if photo and photo is not lead else "",
        amount=amount.group(0) if amount else "",
        others=[{k: a[k] for k in ("source", "title", "link", "date")} for a in story if a is not lead][:8],
        cours=rappels(lead["title"], lead["summary"]),
    )
    # Pertinence : un vrai deal, chiffré, couvert par plusieurs journaux, passe devant ;
    # l'âge fait baisser la note, moins vite pour le private equity qui bouge lentement.
    core = RATES if lead["topic"] == "Macro" else DEAL
    age = (time.time() - newest) / 86400
    score = -age * (0.25 if lead["topic"] == "Private equity" else 0.7)
    score += 3 * bool(core.search(lead["title"])) or 2 * (lead["topic"] != "Private equity" and bool(core.search(lead["summary"])))
    score += 1.5 * bool(amount) + min(len(story) - 1, 3) + (lead["source"] in SUBSCRIBED) + 0.5 * bool(photo)
    # Importance sur la semaine : l'âge ne compte plus, la taille du deal compte.
    weight = score + age * (0.25 if lead["topic"] == "Private equity" else 0.7)
    if amount and lead["topic"] in ("Deals", "Private equity"):
        weight += size(amount.group(0))
    return {"score": score, "weight": weight, "newest": newest, "card": result}


def weekly(scored, now):
    """Les infos les plus importantes des 7 derniers jours, de la plus à la moins importante."""
    left, chosen = dict(WEEK_QUOTAS), []
    for s in sorted(scored, key=lambda s: -s["weight"]):
        if now - s["newest"] < WEEK * 86400 and left[s["card"]["topic"]]:
            left[s["card"]["topic"]] -= 1
            chosen.append(s["card"]["link"])
    return chosen


def edition(archive=()):
    """Toutes les cartes utiles, et les liens de celles retenues pour la revue du jour et la semaine.

    `archive` : articles des jours précédents, que les flux ne contiennent peut-être plus."""
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(fetch, FEEDS))
    seen, kept = set(), []
    for article in [a for r in results for a in r] + list(archive):
        key = article["link"].split("?")[0]
        topic = classify(article)
        if topic and key not in seen and article["title"].lower() not in seen:
            seen.update((key, article["title"].lower()))
            article = {**article, "topic": topic}
            article["_names"] = names(article)
            kept.append(article)
    kept.sort(key=lambda a: -a["date"])
    now = time.time()
    scored = [card(s) for s in group(kept) if now - s[0]["date"] < max(MAX_AGE[s[0]["topic"]], WEEK) * 86400]
    scored.sort(key=lambda s: -s["score"])
    cards = [s["card"] for s in scored if now - s["newest"] < MAX_AGE[s["card"]["topic"]] * 86400]

    queues = {t: [c for c in cards if c["topic"] == t][:n] for t, n in QUOTAS.items()}
    missing = sum(QUOTAS.values()) - sum(map(len, queues.values()))
    queues["Deals"] += [c for c in cards if c["topic"] == "Deals"][QUOTAS["Deals"]:][:missing]
    # Un deal, puis une autre rubrique, et ainsi de suite.
    deals, rest = queues.pop("Deals"), []
    while any(queues.values()):
        rest += [q.pop(0) for q in queues.values() if q]
    daily = []
    while deals or rest:
        daily += [q.pop(0) for q in (deals, rest) if q]
    news = {"daily": [c["link"] for c in daily], "week": weekly(scored, now),
            "cards": [s["card"] for s in scored], "time": now, "ai": AI_READY}
    recent = [{k: v for k, v in a.items() if k != "_names"} for a in kept if now - a["date"] < ARCHIVE_DAYS * 86400]
    return news, recent


def saved_articles(folder):
    """L'archive de la publication précédente : sur GitHub, relue sur le site ; sinon, dans le dossier."""
    repository = os.environ.get("GITHUB_REPOSITORY")
    if not repository:
        path = folder / "archive.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    owner, name = repository.split("/")
    url = f"https://{owner}.github.io/{name}/archive.json?t={int(time.time())}"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=15, context=_ssl) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            if error.code == 404:  # toute première publication
                return []
            print("Archive illisible :", error)
        except (OSError, ValueError) as error:
            print("Archive illisible :", error)
        time.sleep(3)
    # Publier sans elle effacerait la semaine : on garde la version en ligne, prochain essai dans une heure.
    sys.exit("Archive de la semaine injoignable : la version en ligne précédente est conservée.")


AI_READY = importlib.util.find_spec("anthropic") is not None

TEXT = {"type": "string"}


def obj(**properties):
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


SCHEMA = obj(
    resume=TEXT,
    est_un_deal={"type": "boolean"},
    acquereur=TEXT, cible=TEXT, montant=TEXT, secteur=TEXT, type_operation=TEXT,
    logique=TEXT,
    notion=TEXT,
    rappel=TEXT,
    oeil_ts={"type": "array", "items": TEXT},
)

SYSTEM = """Tu rédiges en français une fiche de lecture pour un étudiant qui commence un stage en M&A.
Tu ne disposes que du titre, du résumé et parfois d'autres titres sur le même sujet : les faits de la fiche viennent uniquement de là.
Pour tout élément du deal absent de ce texte, écris « non communiqué ».
- resume : deux phrases qui disent l'essentiel.
- est_un_deal : vrai seulement si l'article porte sur une opération précise.
- logique : la logique stratégique ou l'enjeu ; signale clairement ce qui est une hypothèse de ta part.
- notion et rappel : une notion de cours utile ici, expliquée en trois phrases au plus.
- oeil_ts : deux ou trois points qu'une équipe Transaction Services vérifierait.
Si ce n'est pas un deal, mets « non communiqué » dans les champs du deal et une liste vide dans oeil_ts."""


class FicheError(Exception):
    pass


def describe(article):
    lines = [f"Titre : {article['title']}", f"Résumé : {article['summary']}"]
    lines += [f"Autre titre sur le sujet : {o['title']} ({o['source']})" for o in article["others"]]
    return "\n".join(lines)


def make_fiche(article):
    try:
        import anthropic
    except ImportError:
        raise FicheError("Fiche IA pas encore activée : installe la bibliothèque « anthropic » (voir LISEZMOI).")
    try:
        response = anthropic.Anthropic().beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=SYSTEM,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": describe(article)}],
        )
        if response.stop_reason != "end_turn":
            raise FicheError("La fiche n'a pas pu être rédigée. Réessaie.")
        return json.loads(next(b.text for b in response.content if b.type == "text"))
    except anthropic.AuthenticationError:
        raise FicheError("Clé d'API refusée : vérifie ANTHROPIC_API_KEY.")
    except anthropic.RateLimitError:
        raise FicheError("Trop de demandes : réessaie dans un instant.")
    except anthropic.APIStatusError as error:
        print("Erreur API :", error)
        raise FicheError(f"L'IA a renvoyé une erreur ({error.status_code}).")
    except anthropic.APIConnectionError:
        raise FicheError("Impossible de joindre l'IA : vérifie la connexion.")
    except TypeError as error:  # aucun identifiant configuré
        print("Erreur :", error)
        raise FicheError("Aucune clé d'API configurée (voir LISEZMOI).")


def fiche(link):
    """Une fiche n'est payée qu'une fois : elle est ensuite relue sur le disque."""
    with _lock:
        saved = json.loads(FICHES.read_text()) if FICHES.exists() else {}
        if link not in saved:
            article = next((c for c in edition()[0]["cards"] if c["link"] == link), None)
            if not article:
                raise FicheError("Cet article n'est plus dans les flux, je ne peux plus faire sa fiche.")
            saved[link] = make_fiche(article)
            FICHES.write_text(json.dumps(saved, ensure_ascii=False, indent=1))
        return saved[link]


class Handler(BaseHTTPRequestHandler):
    def reply(self, body, kind="application/json; charset=utf-8", status=200):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.partition("?")[0]
        if path == "/":
            self.reply((HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif path == "/sw.js":
            self.reply((HERE / "sw.js").read_bytes(), "text/javascript; charset=utf-8")
        elif path == "/icon.png":
            self.reply((HERE / "icon.png").read_bytes(), "image/png")
        elif path == "/news.json":
            self.reply(edition()[0])
        else:
            self.reply({"error": "Page introuvable"}, status=404)

    def do_POST(self):
        # Exiger du JSON empêche un autre site web de déclencher des appels payants.
        if self.path != "/api/fiche" or self.headers.get("Content-Type") != "application/json":
            return self.reply({"error": "Requête refusée"}, status=400)
        try:
            length = min(int(self.headers.get("Content-Length", 0)), 4000)
            link = json.loads(self.rfile.read(length))["link"]
        except (ValueError, KeyError, TypeError):
            return self.reply({"error": "Requête illisible"}, status=400)
        try:
            self.reply(fiche(link))
        except FicheError as error:
            self.reply({"error": str(error)}, status=503)


def export(folder):
    """Version en ligne : des fichiers fixes, refaits toutes les heures par GitHub."""
    news, recent = edition(saved_articles(folder))
    if len(news["daily"]) < 5:
        sys.exit("Trop peu d'articles reçus : la version en ligne précédente est conservée.")
    news["ai"] = False  # pas de clé d'API sur un site public
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("index.html", "sw.js", "icon.png"):
        shutil.copy(HERE / name, folder / name)
    (folder / "news.json").write_text(json.dumps(news, ensure_ascii=False), encoding="utf-8")
    (folder / "archive.json").write_text(json.dumps(recent, ensure_ascii=False), encoding="utf-8")
    print(f"{len(news['cards'])} articles exportés, dont {len(news['daily'])} dans la revue du jour "
          f"et {len(news['week'])} dans la semaine. Archive : {len(recent)} articles.")


if __name__ == "__main__":
    if "--export" in sys.argv:
        export(Path(sys.argv[sys.argv.index("--export") + 1]))
        sys.exit()
    wifi = "--wifi" in sys.argv
    server = ThreadingHTTPServer(("0.0.0.0" if wifi else "127.0.0.1", PORT), Handler)
    print(f"Sur cet ordinateur : http://localhost:{PORT}")
    if wifi:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            try:
                probe.connect(("10.255.255.255", 1))
                print(f"Sur le téléphone (même Wi-Fi) : http://{probe.getsockname()[0]}:{PORT}")
            except OSError:
                print("Aucun réseau détecté.")
    threading.Thread(target=edition, daemon=True).start()  # prépare les articles dès le lancement
    server.serve_forever()
