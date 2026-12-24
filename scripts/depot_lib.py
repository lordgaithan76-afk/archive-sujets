#!/usr/bin/env python3
"""Archive.Sujets : classificateur universel des fichiers du dépôt.

Règle d'or : AUCUN document n'est jeté parce que son nom est « mal écrit ».
Un nom qui suit une convention est lu comme tel ; tout autre nom est analysé
mot par mot (série, classe, matière, année, type). Ce que le nom ne dit pas est
complété (série « Non précisée », examen « Probatoire + BAC ») et signalé dans
le rapport, mais le fichier reste visible sur le site.

Conventions reconnues (les deux sont facultatives) :
  A)  SERIE_EXAMEN_MATIERE_Titre.pdf          ex. C-D_BAC_chimie_Evaluation-1-Mongo-Beti.pdf
  B)  classe_series_matiere_annee_detail.pdf  ex. tle_C-D_chimie_2025_sequence-4.pdf
Tout le reste : nom libre (casse, accents, espaces, préfixes, dossiers atypiques
acceptés ; les anomalies sont seulement listées dans rapport-depot.md).

Module sans aucune dépendance (Python 3 seul). Les autres scripts du dossier
scripts/ l'importent : ``import depot_lib as L``.
"""
import hashlib
import json
import os
import re
import subprocess
import unicodedata
from pathlib import Path
from urllib.parse import quote, unquote

# Le script vit dans scripts/ ; la racine du dépôt est son dossier parent.
RACINE = Path(__file__).resolve().parent.parent
BASE_URL = "https://lordgaithan76-afk.github.io/archive-sujets/"

DOSSIERS_IGNORES = {".git", ".github", "node_modules", "__pycache__", ".venv", "venv",
                    "prive", "scripts"}  # prive/ = PDF payants hors du site public
EXT_PDF = {".pdf"}
EXT_IMG = {".jpg", ".jpeg", ".png", ".webp"}
EXT_TECH = {".html", ".htm", ".js", ".mjs", ".json", ".py", ".yml", ".yaml", ".xml", ".txt", ".md",
            ".css", ".webmanifest", ".ico", ".svg", ".map", ".csv", ".woff", ".woff2"}

# Séries présentées sur le site, dans l'ordre d'affichage.
TOUTES_SERIES = ["A", "C", "D", "F4BE", "F4BA", "TP"]
NON_PRECISEE = "Non précisée"
EX_DEFAUT = ["Probatoire", "BAC"]
# Types de documents VENDUS (200 F, via WhatsApp). Tout le reste est gratuit.
#  - recueil        : livret, annales, « tous les sujets … »
#  - sujet-corrige  : un PDF « Sujet et Corrigé … »
#  - corrige-examen : corrigé d'une épreuve d'examen (sujet + corrigé vendus ensemble)
# Pour vendre aussi les corrigés isolés d'exercices, ajoute "corrige" ci-dessous.
KINDS_PAYANTS = {"recueil", "sujet-corrige", "corrige-examen"}
SERIES_GENIE_CIVIL = ["F4BE", "F4BA", "TP"]

# --------------------------------------------------------------- utilitaires ---

def sans_accent(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s) if unicodedata.category(c) != "Mn")


SEP = re.compile(r"[\s_\-–—‑‒.,;:!?()\[\]{}&/|+'’`\"«»]+")


def decouper(texte):
    """Découpe en mots, accents retirés et minuscules (pour comparer)."""
    return [t for t in SEP.split(sans_accent(texte).lower()) if t]


def decouper_orig(texte):
    """Même découpage mais en gardant les accents et la casse (pour afficher)."""
    return [t for t in SEP.split(unicodedata.normalize("NFC", texte)) if t]


def url_fichier(chemin):
    """Chemin relatif -> URL valide (espaces, accents, &, ', parenthèses encodés)."""
    return quote(chemin, safe="/")


def chemin_depuis_url(u):
    return unquote(u)


def stem_propre(nom):
    """Nom sans extension, sans « (1) (1) », sans « (PDF) », sans « _ Archive.Sujets »."""
    base = os.path.splitext(nom)[0]
    avant = None
    while avant != base:
        avant = base
        base = re.sub(r"\s*\(\s*\d+\s*\)\s*$", "", base)
        base = re.sub(r"\s*\(\s*pdf\s*\)\s*$", "", base, flags=re.I)
        base = re.sub(r"\s*[_\-–—]?\s*Archive\.Sujets\s*$", "", base, flags=re.I)
        base = base.strip(" _-–—")
    return unicodedata.normalize("NFC", base)


# ---------------------------------------------------------------- séries ---
# Codes reconnus, tous en majuscules. Les alias (A4, AB, F4, TC, TD…) sont ramenés
# à des codes canoniques et signalés « à vérifier » quand l'ambiguïté reste.
CODES_SERIES = ["F4BE", "F4BA", "MVPL", "CMA", "ACA", "ACC", "MHB", "ESF", "IH", "TI", "TP",
                "GT", "CG", "F1", "F3", "F8", "CHTI", "A", "C", "D", "E"]
# TP = Travaux publics. Dans un nom libre, « tp » veut souvent dire « travaux pratiques » : il n'est lu comme
# série que dans une position explicite (SERIE_EXAMEN_… ou écrit collé à la classe : 1TP, TTP).
SERIES_AMBIGUES = {"TP"}
ALIAS_SERIES = {"A4": ["A"], "AB": ["A"], "F4": ["F4BE", "F4BA", "TP"],
                 "TC": ["C"], "TD": ["D"], "TB": ["B"], "TI": ["TI"],
                 "CHTI": ["CH-TI"], "CH-TI": ["CH-TI"]}
MOTS_NON_SERIES = {"DE", "CE", "ET", "LA", "LE", "AD", "AE"}
# Séries techniques sans ambiguïté : reconnues n'importe où dans un nom libre.
SERIES_SURES = {"F1", "F3", "F8", "F4", "F4BE", "F4BA", "ACA", "ACC", "MHB", "MVPL", "CMA", "ESF"}


def serie_depuis_mot(mot, libre=False):
    """'cd' -> ['C','D'] ; 'ti' -> ['TI'] ; 'ecm' -> None. libre=True : nom libre (« tp » n'est pas une série)."""
    m = mot.upper()
    if m in MOTS_NON_SERIES or (libre and m in SERIES_AMBIGUES):
        return None
    if m in ALIAS_SERIES:
        return list(ALIAS_SERIES[m])
    out, i = [], 0
    while i < len(m):
        for code in CODES_SERIES:
            if m.startswith(code, i):
                out.append(code)
                i += len(code)
                break
        else:
            return None
    return out or None


def fusion_series(listes):
    vu = []
    for l in listes:
        for s in l:
            if s not in vu:
                vu.append(s)
    return vu


ORDRE_SERIES = ["A", "C", "D", "E", "TI", "F4BE", "F4BA", "TP", "GT", "MHB",
                "F1", "F3", "F8", "ACA", "ACC", "CG", "CMA", "MVPL", "ESF", "IH", "CH-TI"]


def normaliser_series(items):
    """Liste brute de codes -> liste canonique dédoublonnée, dans l'ordre du site.

    Tolère les espaces, la casse, les accents, les séparateurs (-, +, /, espaces).
    Les jetons illisibles sont écartés (jamais vus dans le catalogue comme code).
    """
    vus, hors = [], []
    brut = []
    for it in items or []:
        for morceau in re.split(r"[-+/\s,;]+", str(it)):
            if morceau.strip():
                brut.append(morceau.strip())
    for b in brut:
        s = serie_depuis_mot(b)
        if not s:
            hors.append(b)
            continue
        for code in s:
            if code not in vus:
                vus.append(code)
    vus.sort(key=lambda c: ORDRE_SERIES.index(c) if c in ORDRE_SERIES else 99)
    return vus, hors


def classe_serie_collee(mot):
    """'1f4be' -> ('Probatoire', ['F4BE']) ; 'ttp' -> ('BAC', ['TP']) ; sinon None.
    Préfixe 1 = 1ère (Probatoire), 2 = Seconde, T = Terminale (BAC)."""
    m = re.fullmatch(r"(1|2|t)([a-z0-9]+)", sans_accent(mot).lower())
    if not m:
        return None
    pref, reste = m.groups()
    if pref == "t" and len(reste) < 2:
        return None
    ser = serie_depuis_mot(reste)
    if not ser:
        return None
    return {"1": "Probatoire", "2": "Seconde", "t": "BAC"}[pref], ser


def series_texte(spec):
    """'A-C-D' / 'AC-D' / 'F4BE-F4BA' / 'TOUTES' -> liste ou None si illisible."""
    if sans_accent(spec).upper() in {"TOUTES", "TOUS", "TOUTE"}:
        return list(TOUTES_SERIES)
    parts = [p for p in re.split(r"[-+,\s]+", spec) if p]
    res = []
    for p in parts:
        s = serie_depuis_mot(p)
        if not s:
            cc = classe_serie_collee(p)
            s = cc[1] if cc else None
        if not s:
            return None
        res.append(s)
    return fusion_series(res) or None


# ------------------------------------------------------- examen / classe ---
MOT_EXAMEN = {
    "bac": "BAC", "tle": "BAC", "terminale": "BAC", "terminales": "BAC",
    "probatoire": "Probatoire", "probatorie": "Probatoire", "probat": "Probatoire",
    "1ere": "Probatoire", "1re": "Probatoire", "premiere": "Probatoire",
    "2nde": "Seconde", "2de": "Seconde", "seconde": "Seconde",
    "bepc": "BEPC", "3e": "BEPC", "3eme": "BEPC",
    "4e": "4e", "4eme": "4e", "5e": "5e", "5eme": "5e", "6e": "6e", "6eme": "6e",
}
CLASSE_DE_EXAMEN = {"BAC": "Terminale", "Probatoire": "Première", "Seconde": "Seconde"}


def examen_texte(mot):
    return MOT_EXAMEN.get(sans_accent(mot).lower())


# --------------------------------------------------------------- matières ---
MATIERES_MOTS = {
    "mathematiques": "Mathématiques", "mathematique": "Mathématiques", "maths": "Mathématiques",
    "math": "Mathématiques",
    "physique": "Physique", "chimie": "Chimie", "pct": "PCT",
    "svteehb": "SVTEEHB", "svt": "Sciences de la vie et de la Terre",
    "informatique": "Informatique", "info": "Informatique",
    "francais": "Français", "litterature": "Français", "literature": "Français",
    "histoire": "Histoire et géographie", "geographie": "Histoire et géographie",
    "geo": "Histoire et géographie",
    "anglais": "Anglais", "english": "Anglais", "allemand": "Allemand", "espagnol": "Espagnol",
    "philosophie": "Philosophie", "philo": "Philosophie", "ecm": "ECM",
    "electrotechnique": "Électrotechnique", "electricite": "Électricité", "comptabilite": "Comptabilité",
}
MATIERES_PHRASES = [
    ("langues nationales", "Langues nationales"), ("langue nationale", "Langues nationales"),
    ("langue francaise", "Français"), ("culture generale", "Français"),
    ("education civique", "ECM"), ("mecanique appliquee", "Mécanique appliquée"),
]
GENIE_CIVIL = {
    "beton", "topographie", "topometrie", "geodesie", "geotechnique", "geotechnie", "metre", "metres",
    "chantier", "chantiers", "batiment", "batiments", "ouvrage", "ouvrages", "terrassement",
    "materiaux", "construction", "constructions", "dessin", "architecture", "plan", "plans",
    "implantation", "routiere", "routier", "structures", "structure", "cheminement", "tamisage",
    "ciment", "mur", "murs", "maconnerie", "pont", "ponts", "maison", "travaux", "etude"
}
GENIE_CIVIL_FAIBLE = {"etude", "travaux"}
GENIE_CIVIL_FORT = GENIE_CIVIL - GENIE_CIVIL_FAIBLE


def matiere_depuis_mots(mots, genie=True):
    """Retourne (matière, index_du_mot) ou (None, -1)."""
    texte = " " + " ".join(mots) + " "
    for phrase, nom in MATIERES_PHRASES:
        if " " + phrase + " " in texte:
            return nom, -2
    for i, m in enumerate(mots):
        if m in MATIERES_MOTS:
            return MATIERES_MOTS[m], i
        if genie and m in GENIE_CIVIL_FORT:
            return "Génie civil", i
    return None, -1


JOLI_MATIERE = {"mecanique": "mécanique", "electrotechnique": "électrotechnique", "electricite": "électricité",
                "comptabilite": "comptabilité", "economie": "économie", "metalliques": "métalliques",
                "metallique": "métallique", "vehicules": "véhicules", "hygiene": "hygiène",
                "geotechnique": "géotechnique", "etude": "étude", "electronique": "électronique"}


def joli_slug(slug):
    mots = unicodedata.normalize("NFC", slug).replace("-", " ").strip().split()
    s = " ".join(JOLI_MATIERE.get(sans_accent(m).lower(), m) for m in mots)
    return s[:1].upper() + s[1:]


# --------------------------------------------------------- type de document ---
CORR = {"corrige", "corriges", "corrigee", "corrigees", "correction", "corrections", "solution", "solutions"}
FORT = {"sequence", "evaluation", "devoir", "controle", "epreuve", "compo", "composition", "examen",
        "session", "blanc", "zero", "ds", "dc", "interrogation"}
EXOS = {"td", "exercices", "exercice", "qcm", "tp"}
COURS = {"cours", "resume", "fascicule", "support", "citations", "formules", "memento", "guide", "fiche"}
RECUEIL = {"annales", "livret", "recueil", "sujets"}


def type_document(mots):
    t = set(mots)
    texte = " " + " ".join(mots) + " "
    if t & RECUEIL or " tous les sujet " in texte or " tous les sujets " in texte:
        return "recueil"
    if "sujet" in t and t & CORR:
        return "sujet-corrige"
    if t & COURS:
        return "cours"
    if t & CORR:
        return "exercices" if t & EXOS else "corrige"
    if t & FORT or any(re.fullmatch(r"eb\d*", m) for m in mots):
        return "sujet"
    if t & EXOS or any(m in ("serie", "series") and i + 1 < len(mots) and mots[i + 1].isdigit()
                       for i, m in enumerate(mots)):
        return "exercices"
    if "sujet" in t:
        return "sujet"
    return "ressource"


# ------------------------------------------------------------ embellissement ---
JOLI = {
    "evaluation": "évaluation", "sequence": "séquence", "epreuve": "épreuve", "controle": "contrôle",
    "corrige": "corrigé", "corriges": "corrigés", "litterature": "littérature", "francais": "français",
    "geographie": "géographie", "mathematiques": "mathématiques", "resistance": "résistance",
    "materiaux": "matériaux", "beton": "béton", "arme": "armé", "metre": "métré",
    "geotechnique": "géotechnique", "1ere": "1ère", "td": "TD", "ds": "DS", "tp": "TP", "ecm": "ECM",
    "pct": "PCT", "svt": "SVT", "qcm": "QCM", "tle": "Tle", "resume": "résumé", "etude": "étude",
    "prevoyance": "prévoyance", "theorique": "théorique", "premiere": "première", "svteehb": "SVTEEHB",
}


def titre_depuis_mots(orig, norm, serie_idx):
    sortie, i = [], 0
    while i < len(orig):
        if i in serie_idx:
            j = i
            bloc = []
            while j < len(orig) and j in serie_idx:
                bloc.append(norm[j].upper())
                j += 1
            sortie.append("-".join(bloc))
            i = j
            continue
        sortie.append(JOLI.get(norm[i], orig[i]) if orig[i] == norm[i] else orig[i])
        i += 1
    t = " ".join(sortie).strip()
    return t[:1].upper() + t[1:]


# ------------------------------------------------------------------- analyse ---
CLASSE_B = {"1ere": "Probatoire", "2nde": "Seconde", "tle": "BAC", "3e": "BEPC", "4e": "4e", "5e": "5e",
            "6e": "6e", "bepc": "BEPC"}
DOSSIER_SERIES = {"a": ["A"], "cd": ["C", "D"], "c-d": ["C", "D"], "f4": ["F4BE", "F4BA", "TP"], "tp": ["TP"],
                  "f4be": ["F4BE"], "f4ba": ["F4BA"],
                  "toutes": list(TOUTES_SERIES), "autres-pays": list(TOUTES_SERIES)}


def annee_dans(texte):
    m = re.search(r"(?<!\d)((?:19|20)\d\d)(?!\d)", texte)
    return int(m.group(1)) if m else None


def analyser_nom(chemin):
    """Analyse un chemin relatif. Ne lève jamais d'erreur : un nom bizarre reste classé."""
    nom = chemin.split("/")[-1]
    dossiers = [d for d in chemin.split("/")[:-1]]
    stem = stem_propre(nom)
    r = {"serie": None, "serie_src": "aucune", "ex": None, "ex_src": "defaut", "matiere": None,
         "annee": None, "titre": None, "detail": None, "source": "libre", "notes": []}

    parts = stem.split("_")
    # ---- convention A : SERIE_EXAMEN_MATIERE_Titre
    if len(parts) >= 4:
        ser = series_texte(parts[0])
        exa = MOT_EXAMEN.get(sans_accent(parts[1]).lower())
        if ser and exa:
            mats = decouper(parts[2])
            mat, _ = matiere_depuis_mots(mats, genie=False)
            r.update(serie=ser, serie_src="nom", ex=[exa], ex_src="nom", source="convention A",
                     matiere=mat or joli_slug(parts[2]))
            titre = " ".join(p.replace("-", " ") for p in parts[3:]).strip()
            r["titre"] = titre[:1].upper() + titre[1:]
            r["detail"] = r["titre"]
            r["annee"] = annee_dans(titre)
            r["mots_titre"] = decouper(titre)
            if sans_accent(parts[0]).upper() in {"TOUTES", "TOUS", "TOUTE"}:
                r["serie_src"] = "nom (TOUTES)"
            return _completer(r, dossiers)
    # ---- convention B : classe_series_matiere_annee_detail
    if len(parts) >= 4 and sans_accent(parts[0]).lower() in CLASSE_B:
        ser = series_texte(parts[1])
        if ser and (parts[3].lower() == "na" or re.fullmatch(r"(19|20)\d\d", parts[3])):
            mats = decouper(parts[2])
            mat, _ = matiere_depuis_mots(mats, genie=False)
            r.update(serie=ser, serie_src="nom", ex=[CLASSE_B[sans_accent(parts[0]).lower()]], ex_src="nom",
                     source="convention B", matiere=mat or joli_slug(parts[2]))
            r["annee"] = None if parts[3].lower() == "na" else int(parts[3])
            det = " ".join(p.replace("-", " ") for p in parts[4:]).strip()
            r["detail"] = det[:1].upper() + det[1:] if det else None
            r["titre"] = (r["matiere"] + (" " + str(r["annee"]) if r["annee"] else "")
                          + (" · " + r["detail"] if r["detail"] else ""))
            r["mots_titre"] = decouper(" ".join(parts[2:]))
            return _completer(r, dossiers)

    # ---- nom libre
    orig = decouper_orig(stem)
    norm = [sans_accent(o).lower() for o in orig]
    n = len(norm)
    consommes, serie_idx = set(), set()
    exs, series = [], []
    i = 0
    while i < n:
        m = norm[i]
        cc = classe_serie_collee(m)
        if cc and not MOT_EXAMEN.get(m):
            if cc[0] not in exs:
                exs.append(cc[0])
            series.append(cc[1])
            consommes.add(i)
            serie_idx.add(i)
            i += 1
            continue
        exa = MOT_EXAMEN.get(m)
        t_seul = (m == "t" and i + 1 < n and serie_depuis_mot(norm[i + 1], True) is not None
                  and norm[i + 1] not in ("de", "et"))
        if exa or t_seul:
            exa = exa or "BAC"
            if exa not in exs:
                exs.append(exa)
            consommes.add(i)
            j = i + 1
            while j < n:
                if norm[j] == "et":
                    j += 1
                    continue
                s = serie_depuis_mot(norm[j], True)
                if s is None or MOT_EXAMEN.get(norm[j]):
                    break
                series.append(s)
                serie_idx.add(j)
                consommes.add(j)
                if norm[j] == "ab":
                    r["notes"].append("série « AB » lue comme A : à vérifier")
                j += 1
            i = j
            continue
        i += 1
    if not series:
        for k, m in enumerate(norm):
            if m.upper() in SERIES_SURES:
                series.append(serie_depuis_mot(m) or [m.upper()])
                consommes.add(k)
                serie_idx.add(k)
    if series:
        r["serie"], r["serie_src"] = fusion_series(series), "nom"
    if exs:
        r["ex"], r["ex_src"] = exs, "nom"
    mat, idx = matiere_depuis_mots(norm)
    if mat:
        r["matiere"] = mat
        if idx >= 0:
            consommes.add(idx)
    a = annee_dans(stem)
    r["annee"] = a
    if a is not None:
        for k, m in enumerate(norm):
            if m == str(a):
                consommes.add(k)
                break
    r["mots_titre"] = norm
    if " " in stem:
        t = re.sub(r"\s+", " ", stem.replace("_", " – ")).strip()
        r["titre"] = t[:1].upper() + t[1:]
        r["detail"] = r["titre"]
    else:
        r["titre"] = titre_depuis_mots(orig, norm, serie_idx)
        reste = [JOLI.get(norm[k], orig[k]) if orig[k] == norm[k] else orig[k]
                 for k in range(n) if k not in consommes]
        d = " ".join(reste).strip()
        r["detail"] = d[:1].upper() + d[1:] if d else None
    return _completer(r, dossiers)


def _completer(r, dossiers):
    """Complète série / examen / matière manquants avec le dossier puis des valeurs par défaut."""
    ds = [d.lower() for d in dossiers]
    if not r["matiere"]:
        for d in reversed(ds):
            mat, _ = matiere_depuis_mots(decouper(d))
            if mat:
                r["matiere"] = mat
                break
    if not r["matiere"]:
        r["matiere"] = "Autres matières"
        r["notes"].append("matière non reconnue")
    if not r["serie"]:
        for d in reversed(ds):
            if d in DOSSIER_SERIES:
                r["serie"], r["serie_src"] = list(DOSSIER_SERIES[d]), "dossier"
                break
    if not r["serie"] and r["matiere"] == "Génie civil":
        r["serie"], r["serie_src"] = list(SERIES_GENIE_CIVIL), "matière (Génie civil)"
    if not r["serie"]:
        r["serie"], r["serie_src"] = list(TOUTES_SERIES) + [NON_PRECISEE], "aucune"
    if not r["ex"]:
        r["ex"] = list(EX_DEFAUT)
    return r


# ------------------------------------------------------------ exceptions ---
# Fichier sans code, modifiable sur téléphone : catalogues manuels, séries forcées,
# produits vendus sans PDF dans le dépôt, et matières des séries « bientôt ».
def charger_exceptions(racine=RACINE):
    chemin = racine / "exceptions-catalogue.json"
    if not chemin.is_file():
        return {"produits": [], "cacher": [], "series_force": {}, "bientot_matieres": {}, "regles": {}}
    try:
        data = json.loads(chemin.read_text(encoding="utf-8"))
    except Exception as e:
        print("::warning::exceptions-catalogue.json illisible (%s) : ignoré" % e)
        return {"produits": [], "cacher": [], "series_force": {}, "bientot_matieres": {}, "regles": {}}
    data.setdefault("produits", [])
    data.setdefault("cacher", [])
    data.setdefault("series_force", {})
    data.setdefault("bientot_matieres", {})
    data.setdefault("regles", {})
    return data


# --------------------------------------------------------------- scan du dépôt ---

def date_fichier(racine, chemin):
    """Date du dernier commit (stable d'une exécution à l'autre) ; sinon date de modification."""
    try:
        out = subprocess.run(["git", "log", "-1", "--format=%ct", "--", chemin], cwd=str(racine),
                             capture_output=True, text=True, timeout=20).stdout.strip()
        if out.isdigit():
            return int(out)
    except Exception:
        pass
    return int((Path(racine) / chemin).stat().st_mtime)


def sha1_fichier(p):
    h = hashlib.sha1()
    with open(p, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    return h.hexdigest()


def est_capture(nom):
    return bool(re.match(r"(screenshot|screen shot|capture d.?[ée]cran|img_\d|photo_)", nom, re.I))


def est_ressource_site(chemin):
    nom = chemin.split("/")[-1]
    return "/" not in chemin and bool(re.fullmatch(
        r"(icon[-_ ]?\d*|og[-_]image|favicon|apple-touch-icon|logo|splash[-_\d x]*)\.(png|ico|jpg|jpeg|webp|svg)",
        nom, re.I))


def lister(racine):
    """Tous les fichiers (chemin relatif, taille), sauf dossiers techniques."""
    racine = Path(racine)
    res = []
    for dp, dn, fn in os.walk(racine):
        dn[:] = sorted(d for d in dn if d not in DOSSIERS_IGNORES)
        for f in sorted(fn):
            if f == "rapport-depot.md" and Path(dp) == racine:
                continue
            p = Path(dp) / f
            if p.is_symlink() or not p.is_file():
                continue
            res.append((p.relative_to(racine).as_posix(), p.stat().st_size))
    return res


# Dossiers connus du dépôt ; tout autre dossier contenant des documents est « atypique ».
DOSSIERS_CONNUS = {"fiches", "apercus-payants", "sujets", "prive"}


def anomalies_du_depot(tous, ecartes):
    """Liste d'anomalies de nommage et de rangement (jamais de rejet, toujours un signalement)."""
    anomalies = []
    bas_map, nfc_map = {}, {}
    for p, _ in tous:
        bas_map.setdefault(unicodedata.normalize("NFC", p).lower(), []).append(p)
        nfc_map.setdefault(unicodedata.normalize("NFC", p), []).append(p)
        nom = p.split("/")[-1]
        if unicodedata.normalize("NFC", p) != p:
            anomalies.append({"f": p, "type": "accents-décomposés (NFD)",
                              "raison": "nom écrit en accents décomposés (fréquent depuis un iPhone/Mac) : renommer en NFC éviterait un lien cassé"})
        if nom != nom.strip() or os.path.splitext(nom)[0] != os.path.splitext(nom)[0].rstrip():
            anomalies.append({"f": p, "type": "espaces en bord de nom", "raison": "espace au début ou à la fin du nom de fichier"})
        ext = os.path.splitext(p)[1].lower()
        if not ext:
            anomalies.append({"f": p, "type": "sans extension", "raison": "aucune extension : le site ne peut pas l'afficher ; ajouter .pdf/.jpg selon le contenu"})
        elif ext in {".zip", ".rar", ".7z"}:
            anomalies.append({"f": p, "type": "archive", "raison": "archive non affichable : la décompresser dans le dépôt ou la déplacer hors du site"})
    # dossiers atypiques : un signalement par dossier racine (pas par fichier)
    dossiers_atyp = {}
    for p, _ in tous:
        parts = p.split("/")
        if len(parts) >= 2:
            top = parts[0]
            if top not in DOSSIERS_CONNUS and top not in {".github", "scripts"}:
                dossiers_atyp.setdefault(top, []).append(p)
    for top, fichiers in sorted(dossiers_atyp.items()):
        anomalies.append({"f": top + "/", "type": "dossier atypique",
                          "raison": "dossier « %s » (%d fichier(s)) non prévu ; tout est classé quand même, mais le rangement conseillé est fiches/ (images), apercus-payants/ (couvertures), racine (PDF)"
                                    % (top, len(fichiers))})
    for k, liste in bas_map.items():
        if len(liste) > 1:
            anomalies.append({"f": liste[0], "type": "casse ambiguë",
                              "raison": "plusieurs fichiers ne diffèrent que par la casse : %s (GitHub Pages est sensible à la casse)" % ", ".join(liste)})
    # doublons déclarés écartés (même contenu)
    for e in ecartes:
        if e.get("cat") == "doublon":
            anomalies.append({"f": e["f"], "type": "doublon de contenu", "raison": e["raison"]})
    return anomalies


def scanner(racine=RACINE, avec_dates=True):
    """Classe TOUS les fichiers. Retourne docs, fiches, ecartes, techniques, anomalies."""
    racine = Path(racine)
    exceptions = charger_exceptions(racine)
    docs, fiches, ecartes, techniques = [], [], [], []
    par_hash = {}
    for chemin, taille in lister(racine):
        ext = os.path.splitext(chemin)[1].lower()
        nom = chemin.split("/")[-1]
        if ext in EXT_TECH:
            techniques.append(chemin)
            continue
        if ext in EXT_PDF or ext in EXT_IMG:
            if ext in EXT_IMG and est_ressource_site(chemin):
                ecartes.append({"f": chemin, "cat": "ressource du site", "raison": "icône / image du site, pas un document"})
                continue
            if ext in EXT_IMG and est_capture(nom):
                ecartes.append({"f": chemin, "cat": "capture d'écran", "raison": "capture d'écran : à supprimer ou à renommer si c'est une fiche"})
                continue
            if taille == 0:
                ecartes.append({"f": chemin, "cat": "vide", "raison": "fichier vide (0 octet)"})
                continue
            h = sha1_fichier(racine / chemin)
            par_hash.setdefault(h, []).append(chemin)
            continue
        raison = ("pas d'extension : impossible à afficher" if not ext
                  else "archive : non affichable sur le site (à décompresser dans le dépôt)" if ext in {".zip", ".rar", ".7z"}
                  else "type de fichier non pris en charge (%s)" % ext)
        ecartes.append({"f": chemin, "cat": "non pris en charge", "raison": raison})

    # ---- doublons exacts (même contenu) : on garde la meilleure copie visible
    def qualite(c):
        a = analyser_nom(c)
        return (0 if a["source"].startswith("convention") else 1, len(c), c)

    canon = []
    for h, chemins in par_hash.items():
        chemins.sort(key=qualite)
        canon.append((chemins[0], h))
        for d in chemins[1:]:
            ecartes.append({"f": d, "cat": "doublon",
                            "raison": "même contenu exact que « %s » (copie masquée, le fichier reste sur GitHub)" % chemins[0],
                            "doublon_de": chemins[0]})
    canon.sort()

    for chemin, h in canon:
        ext = os.path.splitext(chemin)[1].lower()
        taille = (racine / chemin).stat().st_size
        a = analyser_nom(chemin)
        date = date_fichier(racine, chemin) if avec_dates else 0
        if ext in EXT_IMG:
            sr, src = a["serie"], a["serie_src"]
            if src == "aucune":
                sr, src = list(SERIES_GENIE_CIVIL), "défaut des fiches"
            fiches.append({"f": chemin, "t": a["titre"], "m": a["matiere"], "sr": sr, "size": taille,
                           "date": date, "sr_src": src})
            continue
        kind = type_document(a.get("mots_titre") or decouper(chemin.split("/")[-1]))
        d = {"f": chemin, "t": a["titre"], "m": a["matiere"], "sr": a["serie"], "ex": a["ex"], "size": taille,
             "date": date, "kind": kind, "exam": kind == "sujet", "sr_src": a["serie_src"], "ex_src": a["ex_src"],
             "src": a["source"]}
        if a["annee"]:
            d["annee"] = a["annee"]
        if a["detail"]:
            d["detail"] = a["detail"]
        if a["notes"]:
            d["notes"] = a["notes"]
        docs.append(d)

    associer_corriges(docs)

    # ---- exceptions manuelles (sans code)
    cacher = {c if isinstance(c, str) else c.get("f", "") for c in exceptions["cacher"]}
    par_id = {}
    for prod in exceptions["produits"]:
        f = prod.get("f") or prod.get("id") or ""
        par_id[f] = prod
    gardes = []
    for d in docs:
        if d["f"] in cacher:
            d["_cacher"] = True
            continue
        prod = next((p for p in exceptions["produits"] if p.get("f") == d["f"]), None)
        if prod:
            for champ in ("matiere", "detail"):
                if prod.get(champ):
                    d[champ] = prod[champ]
            if prod.get("titre"):
                d["t"] = prod["titre"]
            if prod.get("serie") or prod.get("series"):
                d["sr"], _hors = normaliser_series(prod.get("serie") or prod.get("series"))
            if prod.get("acces"):
                d["acces_force"] = prod["acces"]
            if prod.get("type"):
                d["kind"] = prod["type"]
        gardes.append(d)
    docs = gardes

    payants = {d["f"] for d in docs if d["kind"] in KINDS_PAYANTS or d.get("acces_force") == "payant"}
    gratuits = []
    for d in docs:
        if d["f"] in payants or d.get("_cacher"):
            continue
        d["acces"] = "gratuit"
        gratuits.append(d)
    for d in docs:
        if d["f"] in payants:
            d["acces"] = "payant"
            d["id"] = "p" + hashlib.sha1(d["f"].encode("utf-8")).hexdigest()[:10]
        if d.get("corrige") in payants:
            del d["corrige"]  # le lien d'un corrigé vendu n'est jamais exposé
    docs = [d for d in docs if not d.get("_cacher")]

    anomalies = anomalies_du_depot(lister(racine), ecartes)
    return {"docs": docs, "fiches": fiches, "ecartes": ecartes, "techniques": techniques,
            "anomalies": anomalies, "exceptions": exceptions}


def associer_corriges(docs):
    """Relie un sujet à son corrigé quand les noms ne diffèrent que par sujet/corrigé.

    Règle de monétisation : si le sujet est une épreuve d'examen (kind « sujet »),
    le corrigé devient un document PAYANT (« corrige-examen ») et son chemin n'est
    jamais publié. Les corrigés d'exercices/TD restent gratuits et liés en ligne.
    """
    groupes = {}
    marqueurs = CORR | {"sujet", "sujets"}
    for d in docs:
        if d["kind"] in ("recueil", "sujet-corrige", "cours"):
            continue
        mots = decouper(os.path.splitext(d["f"].split("/")[-1])[0])
        mots = [m for m in mots if m not in marqueurs]
        cle = (d["f"].rsplit("/", 1)[0] if "/" in d["f"] else "", tuple(mots))
        groupes.setdefault(cle, []).append(d)
    for lot in groupes.values():
        mots_corr = [d for d in lot if set(decouper(d["f"])) & CORR]
        autres = [d for d in lot if d not in mots_corr]
        if len(mots_corr) == 1 and len(autres) == 1:
            c, s = mots_corr[0], autres[0]
            if s.get("kind") == "sujet" or s.get("exam"):
                # épreuve d'examen : sujet gratuit, corrigé vendu (200 F) sans lien public
                c["kind"], c["exam"] = "corrige-examen", False
                c["corrige_de"] = s["f"]
                s.pop("corrige", None)
            else:
                c["kind"], c["exam"], c["corrige_de"] = "corrige", False, s["f"]
                s["corrige"] = c["f"]
