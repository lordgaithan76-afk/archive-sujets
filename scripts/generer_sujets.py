#!/usr/bin/env python3
"""Archive.Sujets : génère tout ce que lisent le site et l'examen blanc.

Sorties (toujours écrites complètes et lisibles, jamais minifiées) :
  documents.json       tous les PDF / images gratuits du dépôt + anomalies
  sujets-ajouts.js    épreuves gratuites (SUJETS_AJOUTS) + catalogue payant (SUJETS_PAYANTS)
  apercus-payants.js  fiches produits payants : promo (prix actuel / ancien prix), vignettes, pages
  matieres-bientot.js matières proposées pour les séries « bientôt disponibles »
  filieres-data.js    catalogue des filières (depuis filieres.csv)
  catalogue-payant.csv fusion des produits détectés et des produits saisis à la main
  sitemap.xml         pages + documents gratuits, URLs correctement encodées
  sw.js               liste de pré-cache (PRE) maintenue à jour ; version de cache si besoin
  version.json        numéro de version incrémenté quand la coquille change

Aucun fichier n'est jamais rejeté à cause de son nom : voir depot_lib.py.
Lancé par .github/workflows/sujets.yml ; à la main : python3 scripts/generer_sujets.py
"""
import csv
import hashlib
import io
import json
import os
import re
import sys
import unicodedata
from pathlib import Path
from xml.sax.saxutils import escape

import depot_lib as L

RACINE = L.RACINE
SORTIE_DOCUMENTS = RACINE / "documents.json"
SORTIE_SUJETS = RACINE / "sujets-ajouts.js"
SORTIE_APERCUS = RACINE / "apercus-payants.js"
SORTIE_BIENTOT_MATS = RACINE / "matieres-bientot.js"
SORTIE_SITEMAP = RACINE / "sitemap.xml"
SOURCE_FILIERES = RACINE / "filieres.csv"
SOURCE_PAYANT = RACINE / "catalogue-payant.csv"
SORTIE_FILIERES = RACINE / "filieres-data.js"
SOURCE_EXCEPTIONS = RACINE / "exceptions-catalogue.json"
SW_JS = RACINE / "sw.js"
VERSION_JSON = RACINE / "version.json"
PAGES_SITEMAP = ["index.html", "fiches.html", "examen-blanc.html", "filieres.html", "plan-revision.html",
                 "quiz.html", "moteur-demande.html", "bientot.html", "mentions-legales.html",
                 "admin-produits.html"]

FILIERES_DEFAUT = ["CMA", "MVPL", "F3", "F1", "ACA", "ACC", "CG"]
# Séries annoncées « bientôt disponibles » sur l'accueil. Une série sort toute seule de cette liste
# dès qu'un document lui est rattaché. Modifiable dans filieres.csv : @bientot;F3;F1;…
BIENTOT_DEFAUT = ["F3", "F1", "CMA", "MVPL", "ACA", "ACC", "CG", "F8", "ESF", "IH", "CH-TI"]
ANNEES_DEFAUT = (2026, 2012)
PRIX_DEFAUT = 200
EXAMENS = {"probatoire": "Probatoire", "bac": "BAC"}
CLASSE_DE_EXAMEN = L.CLASSE_DE_EXAMEN

AVERTISSEMENTS = []


def avertir(msg):
    AVERTISSEMENTS.append(msg)
    print("::warning::" + msg)


def cle(s):
    return re.sub(r"\s+", " ", L.sans_accent(s)).strip().casefold()


def js_ligne(obj):
    return json.dumps(obj, ensure_ascii=False)


def ecrire_si_change(chemin, texte):
    ancien = chemin.read_text(encoding="utf-8") if chemin.exists() else None
    if ancien == texte:
        print("inchangé : " + chemin.name)
        return False
    chemin.write_text(texte, encoding="utf-8", newline="\n")
    print("mis à jour : " + chemin.name)
    return True


# ------------------------------------------------------------ documents.json ---
def generer_documents(scan, payants):
    chemins_payants = {d["f"] for d in payants}
    ecartes = [e for e in scan["ecartes"]
               if e.get("doublon_de") not in chemins_payants and e["f"] not in chemins_payants]
    rejets = [{"f": e["f"], "raison": e["raison"], "cat": e["cat"]} for e in ecartes]
    # existants : TOUS les PDF/images réellement présents (copies masquées comprises).
    existants = sorted([d["f"] for d in scan["docs"]] + [f["f"] for f in scan["fiches"]]
                       + [e["f"] for e in scan["ecartes"] if e["cat"] == "doublon"])
    texte = json.dumps({"docs": scan["docs"], "fiches": scan["fiches"], "rejets": rejets,
                        "existants": existants, "nb_payants": len(payants),
                        "anomalies": scan["anomalies"]}, ensure_ascii=False, indent=1) + "\n"
    ecrire_si_change(SORTIE_DOCUMENTS, texte)


# ---------------------------------------------------------- catalogue payant ---
ENTETE_PAYANT = """# CATALOGUE DES DOCUMENTS PAYANTS (200 FCFA, vendus via WhatsApp)
# Une ligne par document. Les lignes sont AJOUTÉES TOUTES SEULEMENT quand un recueil, un
# sujet-corrigé ou un corrigé d'épreuve est trouvé dans le dépôt. Tu peux SUPPRIMER le PDF du
# dépôt public après saisie : la ligne reste, donc le produit reste en vente.
# Pour retirer un produit : supprime sa ligne ET son PDF.
# Colonnes : id;titre;matiere;classe;series;examens;annee;type;prix;ancien_prix;vignette;pages;note
#   prix          : prix actuel en FCFA (défaut 200)
#   ancien_prix   : prix barré d'une promotion (laisser vide sinon)
#   vignette      : nom de l'image dans apercus-payants/ (ex. robotisateur-svt.jpg ; laisser vide sinon)
#   pages         : nombre de pages indiqué sur la couverture ; laisser vide = « à vérifier »
#   note          : mention affichée (ex. « pages à vérifier »)
# Saisie sans code : utilise admin-produits.html (bouton « Produits » sur l'accueil).
"""


def classe_de(ex):
    return L.CLASSE_DE_EXAMEN.get(ex[0], ex[0]) if len(ex) == 1 else "Toutes classes"


def lire_catalogue():
    """Lit le CSV avec les 13 colonnes. Retourne (lignes dict, texte_en_têtes)."""
    if not SOURCE_PAYANT.is_file():
        return [], ENTETE_PAYANT
    brut = SOURCE_PAYANT.read_text(encoding="utf-8-sig")
    lignes = []
    for no, raw in enumerate(brut.splitlines(), 1):
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        c = [x.strip() for x in next(csv.reader([s], delimiter=";"))]
        if len(c) < 8 or not c[1].strip():
            avertir("catalogue-payant.csv ligne %d ignorée : 8 colonnes minimum et titre (colonne 2) obligatoire" % no)
            continue
        c += [""] * (13 - len(c))
        lignes.append(c[:13])
    return lignes, brut


def _ex_list(p):
    brut = p.get("ex") or p.get("examens") or []
    if isinstance(brut, str):
        brut = re.split(r"[+,; ]", brut)
    return [str(e).strip() for e in brut if str(e).strip()] or list(L.EX_DEFAUT)


def produit_depuis_doc(d):
    serie, _hors = L.normaliser_series([s for s in (d.get("sr") or []) if s != L.NON_PRECISEE])
    return {
        "id": d["id"], "titre": titre_complet(d), "matiere": d["m"], "classe": classe_de(d.get("ex") or []),
        "serie": serie, "acces": "payant",
        "ex": d.get("ex") or list(L.EX_DEFAUT), "type": d["kind"],
        "annee": d.get("annee"), "prix": PRIX_DEFAUT,
    }


def produit_depuis_exception(p):
    serie, _hors = L.normaliser_series(p.get("serie") or p.get("series") or [])
    ex = _ex_list(p)
    titre = p.get("titre") or "Produit payant"
    pid = p.get("id") or ("m" + hashlib.sha1(titre.encode("utf-8")).hexdigest()[:10])
    return {
        "id": pid, "titre": titre, "matiere": p.get("matiere") or "Autres matières",
        "classe": p.get("classe") or "Toutes classes", "serie": serie, "acces": "payant",
        "ex": ex, "type": p.get("type") or "recueil", "annee": p.get("annee"),
        "prix": int(p.get("prix") or PRIX_DEFAUT), "ancien_prix": p.get("ancien_prix") or None,
        "vignette": p.get("vignette") or None, "pages": p.get("pages"),
        "promo_fin": p.get("promo_fin"),
        "pages_a_verifier": bool(p.get("pages_a_verifier") or not p.get("pages")),
        "note": p.get("note"), "manuel": True,
    }


def titre_complet(d):
    t = d.get("t") or ""
    m = d["m"]
    premier = L.sans_accent(m).lower().split()[0]
    if L.sans_accent(t).lower().startswith(premier):
        return t
    return m + " · " + t


def _csv_ligne(p):
    return [p["id"], p["titre"], p.get("matiere", ""), p.get("classe", ""),
            "-".join(p.get("serie") or []), "+".join(p.get("ex") or []),
            str(p.get("annee") or ""), p.get("type", ""), str(p.get("prix", PRIX_DEFAUT)),
            str(p.get("ancien_prix") or ""), p.get("vignette") or "", str(p.get("pages") or ""),
            p.get("note") or ("pages à vérifier" if p.get("pages_a_verifier") else "")]


def catalogue_payant(payants, exceptions):
    anciennes, _brut = lire_catalogue()
    machine = {c[0]: c for c in anciennes if c[0].strip()}      # lignes gérées, régénérées par id

    lignes_machine = []
    for d in sorted(payants, key=lambda x: x["f"]):
        lignes_machine.append(_csv_ligne(produit_depuis_doc(d)))
    manuels = [produit_depuis_exception(p) for p in exceptions.get("produits", [])]
    for p in manuels:
        lignes_machine.append(_csv_ligne(p))
    for row in lignes_machine:
        machine[row[0]] = row
    machine_rows = sorted(machine.values(), key=lambda r: r[0])

    # les anciennes lignes sans id ne sont reprises que pour un produit SANS PDF
    # dans le dépôt : les payants détectés sont régénérés en lignes machine (avec id).
    payant_basenames = {os.path.basename(d["f"]) for d in payants}
    legacy = [c for c in anciennes
              if not c[0].strip() and os.path.basename(c[1].strip()) not in payant_basenames]

    corps = ENTETE_PAYANT.rstrip("\n") + "\n"
    if legacy:
        corps += "\n".join(";".join(r) for r in legacy) + "\n"
    if machine_rows:
        tampon = io.StringIO()
        csv.writer(tampon, delimiter=";", lineterminator="\n").writerows(machine_rows)
        corps += tampon.getvalue()
    ecrire_si_change(SOURCE_PAYANT, corps.rstrip("\n") + "\n")

    toutes = legacy + machine_rows
    vendus = []
    for c in toutes:
        c = c + [""] * (13 - len(c))
        serie, _hors = L.normaliser_series([s for s in c[4].split("-") if s])
        if not serie:
            serie = list(L.TOUTES_SERIES)
        ex = [e for e in c[5].split("+") if e] or list(L.EX_DEFAUT)
        o = {"id": c[0] or ("p" + hashlib.sha1(c[1].encode("utf-8")).hexdigest()[:10]),
             "matiere": c[2], "classe": c[3], "serie": serie, "acces": "payant",
             "ex": ex, "titre": c[1], "type": c[7]}
        if c[6].isdigit():
            o["annee"] = int(c[6])
        o["prix"] = int(c[8]) if c[8].isdigit() else PRIX_DEFAUT
        if c[9].isdigit():
            o["ancien_prix"] = int(c[9])
        if c[10]:
            o["vignette"] = c[10]
        if c[11].isdigit():
            o["pages"] = int(c[11])
        else:
            o["pages_a_verifier"] = True
        if c[12]:
            o["note"] = c[12]
        for p in manuels:
            if p["id"] == c[0]:
                o.update({k: v for k, v in p.items() if v is not None and k not in ("id",)})
        vendus.append(o)
    return vendus


# ---------------------------------------------------------- sujets-ajouts.js ---
def generer_ajouts(scan, payants, vendus):
    liste = []
    for d in scan["docs"]:
        if d.get("acces") != "gratuit" or not d.get("exam"):
            continue
        ex = d["ex"]
        o = {"matiere": d["m"], "classe": classe_de(ex), "serie": d["sr"], "acces": "gratuit",
             "lien": d["f"], "octets": d["size"], "mo": round(d["size"] / 1048576, 1),
             "ex": ex, "titre": titre_complet(d)}
        if d.get("annee"):
            o["annee"] = d["annee"]
        if d.get("detail"):
            o["detail"] = d["detail"]
        if d.get("corrige"):
            o["corrige"] = d["corrige"]
        liste.append(o)
    liste.sort(key=lambda o: o["lien"])
    corps = ",\n".join(js_ligne(o) for o in liste)
    corps_p = ",\n".join(js_ligne(o) for o in vendus)
    texte = ("/* Généré automatiquement depuis tout le dépôt (racine, fiches/, sujets/…). Ne pas modifier à la main. */\n"
             "const SUJETS_AJOUTS=[\n" + (corps + "\n" if corps else "") + "];\n"
             "/* Documents vendus (recueils, sujets corrigés, corrigés d'épreuve) : catalogue seulement, aucun lien de fichier. */\n"
             "const SUJETS_PAYANTS=[\n" + (corps_p + "\n" if corps_p else "") + "];\n")
    ecrire_si_change(SORTIE_SUJETS, texte)
    return liste


# ---------------------------------------------------------- apercus-payants.js ---
def generer_apercus(vendus):
    rows = [v for v in vendus if v.get("type") in ("recueil", "sujet-corrige", "corrige-examen")]
    rows.sort(key=lambda v: (v.get("type") != "recueil", v["titre"].lower()))
    corps = ",\n".join(js_ligne(v) for v in rows)
    texte = ("/* Généré depuis catalogue-payant.csv + exceptions-catalogue.json. Ne pas modifier à la main.\n"
             "   Vignettes : dépose l'image dans apercus-payants/ et indique son nom en colonne « vignette » du CSV. */\n"
             "const APERCU_PAYANTS=[\n" + (corps + "\n" if corps else "") + "];\n")
    ecrire_si_change(SORTIE_APERCUS, texte)


# --------------------------------------------------------- matieres-bientot.js ---
def generer_bientot_matieres(scan, bientot, exceptions):
    vu = {code: set() for code in bientot}
    for d in scan["docs"]:
        for s in d.get("sr") or []:
            if s in vu:
                vu[s].add(d["m"])
    for code, mats in (exceptions.get("bientot_matieres") or {}).items():
        vu.setdefault(code, set()).update(mats)
    generiques = ["Mathématiques", "Physique", "Chimie", "Français", "Histoire et géographie",
                  "Philosophie", "Sciences de la vie et de la Terre", "Anglais"]
    objet = {code: sorted(mats) or generiques for code, mats in vu.items()}
    corps = json.dumps(objet, ensure_ascii=False, indent=1)
    texte = ("/* Généré automatiquement. Matières suggérées pour chaque série « bientôt disponible » :\n"
             "   plan de révision et examen blanc les proposent même avant le premier PDF. */\n"
             "window.MATIERES_BIENTOT=" + corps + ";\n")
    ecrire_si_change(SORTIE_BIENTOT_MATS, texte)


# ------------------------------------------------------------- sitemap.xml ---
def generer_sitemap(scan):
    def jour(ts):
        import datetime
        return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%d") if ts else ""

    urls = []
    presents = set(scan["techniques"])
    for p in PAGES_SITEMAP:
        if p in presents or (RACINE / p).exists():
            loc = L.BASE_URL if p == "index.html" else L.BASE_URL + L.url_fichier(p)
            urls.append((loc, jour(L.date_fichier(RACINE, p))))
    gratuits = [d for d in scan["docs"] if d.get("acces") == "gratuit"]
    for d in sorted(gratuits + scan["fiches"], key=lambda x: x["f"]):
        urls.append((L.BASE_URL + L.url_fichier(d["f"]), jour(d.get("date", 0))))
    lignes = ['<?xml version="1.0" encoding="UTF-8"?>',
              '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, lm in urls:
        lignes.append("  <url><loc>%s</loc>%s</url>" % (escape(loc), "<lastmod>%s</lastmod>" % lm if lm else ""))
    lignes.append("</urlset>")
    ecrire_si_change(SORTIE_SITEMAP, "\n".join(lignes) + "\n")
    return len(urls)


# ------------------------------------------------------------- sw.js (cache) ---
# Le service worker garde sa logique intacte : on fusionne seulement les noms du
# tableau PRE et on incrémente la version de coquille si la liste change.
PRE_AJOUTS = ["apercus-payants.js", "matieres-bientot.js", "admin-produits.html", "exceptions-catalogue.json"]


def maj_sw():
    if not SW_JS.is_file():
        return False
    brut = SW_JS.read_text(encoding="utf-8")
    m = re.search(r"const PRE=\[([^\]]*)\];", brut, re.S)
    if not m:
        avertir("sw.js : tableau PRE introuvable, liste de pré-cache non mise à jour")
        return False
    entrees = re.findall(r'"([^"]+)"', m.group(1))
    manque = [e for e in PRE_AJOUTS if e not in entrees and (RACINE / e).exists()]
    if not manque:
        return False
    nouvelles = sorted(set(entrees + manque))
    bloc = "const PRE=[" + ",".join('"%s"' % e for e in nouvelles) + "];"
    nouveau = brut[:m.start()] + bloc + brut[m.end():]
    nv = re.sub(r'archive-shell-n(\d+)', lambda x: "archive-shell-n%d" % (int(x.group(1)) + 1), nouveau, count=1)
    changed = ecrire_si_change(SW_JS, nv)
    if changed and VERSION_JSON.is_file():
        try:
            v = json.loads(VERSION_JSON.read_text(encoding="utf-8"))
            v["v"] = int(v.get("v", 1)) + 1
            VERSION_JSON.write_text(json.dumps(v, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
            print("version.json porté à v%s" % v["v"])
        except Exception:
            pass
    return changed


# ------------------------------------------------------------- filieres.csv ---
def generer_filieres():
    filieres = list(FILIERES_DEFAUT)
    bientot = list(BIENTOT_DEFAUT)
    annee_haut, annee_bas = ANNEES_DEFAUT
    prix = PRIX_DEFAUT
    promo_fin = "2026-12-31"
    lignes = []
    if SOURCE_FILIERES.is_file():
        brut = SOURCE_FILIERES.read_text(encoding="utf-8-sig")
        for no, ligne in enumerate(brut.splitlines(), 1):
            s = ligne.strip()
            if not s or s.startswith("#"):
                continue
            champs = [c.strip() for c in next(csv.reader([s], delimiter=";"))]
            if champs[0].lower() == "@filieres":
                v = [c.upper() for c in champs[1:] if c]
                if v:
                    filieres = list(dict.fromkeys(v))
                continue
            if champs[0].lower() == "@annees":
                try:
                    a, b = int(champs[1]), int(champs[2])
                    annee_haut, annee_bas = max(a, b), min(a, b)
                except (IndexError, ValueError):
                    avertir("filieres.csv ligne %d : @annees attend deux années (ex. @annees;2026;2012)" % no)
                continue
            if champs[0].lower() == "@bientot":
                bientot = list(dict.fromkeys(c.upper() for c in champs[1:] if c))
                continue
            if champs[0].lower() == "@prix":
                try:
                    prix = int(champs[1])
                except (IndexError, ValueError):
                    avertir("filieres.csv ligne %d : @prix attend un nombre (ex. @prix;200)" % no)
                continue
            if champs[0].lower() == "@promo":
                if len(champs) > 1 and champs[1]:
                    promo_fin = champs[1]
                continue
            lignes.append((no, champs))

    entrees = {}
    noms_matieres = {}
    for no, c in lignes:
        if len(c) < 3:
            avertir("filieres.csv ligne %d ignorée : il faut au moins filiere;examen;matiere" % no)
            continue
        fil = c[0].upper()
        if fil not in filieres:
            avertir("filieres.csv ligne %d ignorée : filière « %s » absente de la liste %s" % (no, c[0], ", ".join(filieres)))
            continue
        examen = EXAMENS.get(cle(c[1]))
        if not examen:
            avertir("filieres.csv ligne %d ignorée : examen « %s » (écris Probatoire ou BAC)" % (no, c[1]))
            continue
        matiere = re.sub(r"\s+", " ", c[2]).strip()
        if not matiere:
            avertir("filieres.csv ligne %d ignorée : matière vide" % no)
            continue
        annee = None
        if len(c) > 3 and c[3]:
            if not re.fullmatch(r"\d{4}", c[3]) or not (annee_bas <= int(c[3]) <= annee_haut):
                avertir("filieres.csv ligne %d ignorée : année « %s » hors de %d à %d" % (no, c[3], annee_bas, annee_haut))
                continue
            annee = int(c[3])
        detail = re.sub(r"\s+", " ", c[4]).strip() if len(c) > 4 else ""
        km = (fil, examen, cle(matiere))
        matiere = noms_matieres.setdefault(km, matiere)
        k = km + (annee, cle(detail))
        if k in entrees:
            avertir("filieres.csv ligne %d : doublon ignoré" % no)
            continue
        entrees[k] = {"filiere": fil, "examen": examen, "matiere": matiere, "annee": annee, "detail": detail}

    ordre_exam = {"Probatoire": 0, "BAC": 1}
    catalogue = sorted(entrees.values(),
                       key=lambda e: (filieres.index(e["filiere"]), ordre_exam[e["examen"]], cle(e["matiere"]),
                                      -(e["annee"] or 0), cle(e["detail"])))
    ventes = []
    for e in catalogue:
        if e["annee"] is None:
            continue
        o = {"matiere": e["matiere"], "classe": CLASSE_DE_EXAMEN[e["examen"]], "serie": [e["filiere"]],
             "acces": "payant", "annee": e["annee"]}
        if e["detail"]:
            o["detail"] = e["detail"]
        ventes.append(o)

    texte = (
        "/* Généré automatiquement depuis filieres.csv. Ne pas modifier à la main. */\n"
        "const FILIERES=" + js_ligne(filieres) + ";\n"
        "const FIL_ANNEES=" + js_ligne([annee_haut, annee_bas]) + ";\n"
        "const FIL_PRIX=" + str(prix) + ";\n"
        "const FIL_PROMO_FIN=" + js_ligne(promo_fin) + ";\n"
        "const SERIES_BIENTOT=" + js_ligne(bientot) + ";\n"
        "const FIL_CATALOGUE=[\n" + ",\n".join(js_ligne(e) for e in catalogue) + ("\n" if catalogue else "") + "];\n"
        "const SUJETS_FILIERES=[\n" + ",\n".join(js_ligne(o) for o in ventes) + ("\n" if ventes else "") + "];\n"
    )
    ecrire_si_change(SORTIE_FILIERES, texte)
    print("%d ligne(s) de catalogue filières, dont %d sujet(s) en vente" % (len(catalogue), len(ventes)))
    return bientot


def main():
    complet = L.scanner(RACINE)
    payants = [d for d in complet["docs"] if d["kind"] in L.KINDS_PAYANTS or d.get("acces_force") == "payant"]
    scan = dict(complet, docs=[d for d in complet["docs"] if d.get("acces") == "gratuit"])
    exceptions = complet["exceptions"]
    generer_documents(scan, payants)
    vendus = catalogue_payant(payants, exceptions)
    generer_ajouts(scan, payants, vendus)
    generer_apercus(vendus)
    bientot = generer_filieres()
    generer_bientot_matieres(scan, bientot, exceptions)
    n_urls = generer_sitemap(scan)
    maj_sw()
    kinds = {}
    for d in scan["docs"]:
        kinds[d["kind"]] = kinds.get(d["kind"], 0) + 1
    print("\n%d document(s) gratuit(s), %d document(s) payant(s), %d fiche(s), %d anomalie(s) / écart(s), %d épreuve(s) gratuite(s) pour l'examen blanc, %d URL(s) dans le sitemap"
          % (len(scan["docs"]), len(payants), len(scan["fiches"]),
             len(scan["anomalies"]) + len(scan["ecartes"]),
             sum(1 for d in scan["docs"] if d.get("exam")), n_urls))
    if payants:
        print("::warning::%d document(s) payant(s) dans le dépôt : non listés ni téléchargeables depuis le site, mais leur adresse GitHub reste connue. Déplace-les hors du dépôt (voir rapport-depot.md)." % len(payants))
    print("types :", kinds)
    nd = [d for d in scan["docs"] if d["sr_src"] == "aucune"]
    if nd:
        print("%d document(s) sans série détectée : classés « %s »" % (len(nd), L.NON_PRECISEE))
    resume = os.environ.get("GITHUB_STEP_SUMMARY")
    if resume and AVERTISSEMENTS:
        with open(resume, "a", encoding="utf-8") as f:
            f.write("### Points à corriger\n\n")
            for a in AVERTISSEMENTS:
                f.write("- " + a + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
