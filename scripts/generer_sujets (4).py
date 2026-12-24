#!/usr/bin/env python3
"""Archive.Sujets : génère tout ce que lisent le site et l'examen blanc.

  documents.json    tous les PDF / fiches du dépôt (racine, fiches/, sujets/, n'importe quel dossier)
  sujets-ajouts.js  les épreuves (sujets) prêtes pour l'examen blanc chronométré, avec leur corrigé
  sitemap.xml       pages + documents, URLs correctement encodées
  filieres-data.js  catalogue payant des filières (depuis filieres.csv)

Aucun fichier n'est jamais rejeté à cause de son nom : voir depot_lib.py.
Lancé par .github/workflows/liste.yml ; à la main : python3 generer_sujets.py
"""
import csv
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
SORTIE_SITEMAP = RACINE / "sitemap.xml"
SOURCE_FILIERES = RACINE / "filieres.csv"
SOURCE_PAYANT = RACINE / "catalogue-payant.csv"
SORTIE_FILIERES = RACINE / "filieres-data.js"
PAGES_SITEMAP = ["index.html", "fiches.html", "examen-blanc.html", "filieres.html", "plan-revision.html",
                 "quiz.html", "moteur-demande.html", "bientot.html", "mentions-legales.html"]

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
    # un doublon d'un document payant ne doit pas révéler le chemin du payant
    ecartes = [e for e in scan["ecartes"] if e.get("doublon_de") not in chemins_payants and e["f"] not in chemins_payants]
    rejets = [{"f": e["f"], "raison": e["raison"], "cat": e["cat"]} for e in ecartes]
    # existants : TOUS les PDF/images réellement présents (copies masquées comprises).
    # Le site s'en sert pour ne jamais afficher un lien vers un fichier qui n'existe pas.
    existants = sorted([d["f"] for d in scan["docs"]] + [f["f"] for f in scan["fiches"]]
                       + [e["f"] for e in ecartes if e["cat"] == "doublon"])
    texte = json.dumps({"docs": scan["docs"], "fiches": scan["fiches"], "rejets": rejets,
                        "existants": existants, "nb_payants": len(payants)}, ensure_ascii=False, indent=1) + "\n"
    ecrire_si_change(SORTIE_DOCUMENTS, texte)


# ---------------------------------------------------------- sujets-ajouts.js ---
def titre_complet(d):
    """Titre affiché dans l'examen : commence par la matière si le nom ne la dit pas déjà."""
    t = d["t"] or ""
    m = d["m"]
    premier = L.sans_accent(m).lower().split()[0]
    if L.sans_accent(t).lower().startswith(premier):
        return t
    return m + " · " + t


ENTETE_PAYANT = """# CATALOGUE DES DOCUMENTS PAYANTS (200 FCFA, vendus via WhatsApp)
# Une ligne par document. Les lignes sont AJOUTÉES TOUTES SEULES quand un recueil ou un sujet corrigé
# est trouvé dans le dépôt. Tu peux ensuite SUPPRIMER le PDF du dépôt (pour qu'il ne soit plus
# téléchargeable gratuitement) : la ligne reste, donc le produit reste en vente.
# Pour retirer un produit de la vente : supprime sa ligne ET son PDF.
# Colonnes : id;titre;matiere;classe;series;examens;annee;type
"""


def catalogue_payant(payants):
    """Fusionne les documents payants trouvés avec catalogue-payant.csv (qui garde les anciens)."""
    import io
    ancien = SOURCE_PAYANT.read_text(encoding="utf-8-sig") if SOURCE_PAYANT.is_file() else ENTETE_PAYANT
    lignes = []
    for no, brut in enumerate(ancien.splitlines(), 1):
        s = brut.strip()
        if not s or s.startswith("#"):
            continue
        c = [x.strip() for x in next(csv.reader([s], delimiter=";"))]
        if len(c) < 8 or not c[0]:
            avertir("catalogue-payant.csv ligne %d ignorée : il faut 8 colonnes (id;titre;matiere;classe;series;examens;annee;type)" % no)
            continue
        lignes.append(c[:8])
    connus = {c[0] for c in lignes}
    nouvelles = []
    for d in sorted(payants, key=lambda x: x["f"]):
        if d["id"] not in connus:
            nouvelles.append([d["id"], titre_complet(d), d["m"], classe_de(d["ex"]), "-".join(d["sr"]),
                              "+".join(d["ex"]), str(d.get("annee") or ""), d["kind"]])
    if nouvelles:
        tampon = io.StringIO()
        csv.writer(tampon, delimiter=";", lineterminator="\n").writerows(nouvelles)
        texte = ancien.rstrip("\n") + "\n" + tampon.getvalue()
        lignes += nouvelles
    else:
        texte = ancien if ancien.endswith("\n") else ancien + "\n"
    ecrire_si_change(SOURCE_PAYANT, texte)
    vendus = []
    for c in lignes:
        o = {"id": c[0], "matiere": c[2], "classe": c[3], "serie": [s for s in c[4].split("-") if s] or list(L.TOUTES_SERIES),
             "acces": "payant", "ex": [e for e in c[5].split("+") if e] or list(L.EX_DEFAUT), "titre": c[1], "type": c[7]}
        if c[6].isdigit():
            o["annee"] = int(c[6])
        vendus.append(o)
    return vendus


def classe_de(ex):
    return L.CLASSE_DE_EXAMEN.get(ex[0], ex[0]) if len(ex) == 1 else "Toutes classes"


def generer_ajouts(scan, payants):
    liste = []
    for d in scan["docs"]:
        if not d["exam"]:
            continue
        ex = d["ex"]
        classe = classe_de(ex)
        o = {"matiere": d["m"], "classe": classe, "serie": d["sr"], "acces": "gratuit", "lien": d["f"],
             "octets": d["size"], "mo": round(d["size"] / 1048576, 1), "ex": ex, "titre": titre_complet(d)}
        if d.get("annee"):
            o["annee"] = d["annee"]
        if d.get("detail"):
            o["detail"] = d["detail"]
        if d.get("corrige"):
            o["corrige"] = d["corrige"]
        liste.append(o)
    liste.sort(key=lambda o: o["lien"])
    corps = ",\n".join(js_ligne(o) for o in liste)
    vendus = catalogue_payant(payants)  # volontairement SANS chemin de fichier
    corps_p = ",\n".join(js_ligne(o) for o in vendus)
    texte = ("/* Généré automatiquement depuis tout le dépôt (racine, fiches/, sujets/…). Ne pas modifier à la main. */\n"
             "const SUJETS_AJOUTS=[\n" + (corps + "\n" if corps else "") + "];\n"
             "/* Documents vendus (recueils, sujets corrigés) : catalogue seulement, aucun lien de fichier. */\n"
             "const SUJETS_PAYANTS=[\n" + (corps_p + "\n" if corps_p else "") + "];\n")
    ecrire_si_change(SORTIE_SUJETS, texte)
    return liste


# --------------------------------------------------------------- sitemap.xml ---
def generer_sitemap(scan):
    def jour(ts):
        import datetime
        return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%d") if ts else ""

    urls = []
    presents = set(scan["techniques"])
    for p in PAGES_SITEMAP:
        if p in presents:
            loc = L.BASE_URL if p == "index.html" else L.BASE_URL + L.url_fichier(p)
            urls.append((loc, jour(L.date_fichier(RACINE, p))))
    for d in sorted(scan["docs"] + scan["fiches"], key=lambda x: x["f"]):
        urls.append((L.BASE_URL + L.url_fichier(d["f"]), jour(d.get("date", 0))))
    lignes = ['<?xml version="1.0" encoding="UTF-8"?>',
              '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, lm in urls:
        lignes.append("  <url><loc>%s</loc>%s</url>" % (escape(loc), "<lastmod>%s</lastmod>" % lm if lm else ""))
    lignes.append("</urlset>")
    ecrire_si_change(SORTIE_SITEMAP, "\n".join(lignes) + "\n")
    return len(urls)


# ------------------------------------------------------------- filieres.csv ---
def generer_filieres():
    filieres = list(FILIERES_DEFAUT)
    bientot = list(BIENTOT_DEFAUT)
    annee_haut, annee_bas = ANNEES_DEFAUT
    prix = PRIX_DEFAUT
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
                v = [c.upper() for c in champs[1:] if c]
                bientot = list(dict.fromkeys(v))  # liste vide = aucune série « bientôt »
                continue
            if champs[0].lower() == "@prix":
                try:
                    prix = int(champs[1])
                except (IndexError, ValueError):
                    avertir("filieres.csv ligne %d : @prix attend un nombre (ex. @prix;200)" % no)
                continue
            lignes.append((no, champs))

    entrees = {}  # clé unique -> objet
    noms_matieres = {}  # (filière, examen, clé matière) -> premier nom écrit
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
    catalogue = sorted(
        entrees.values(),
        key=lambda e: (filieres.index(e["filiere"]), ordre_exam[e["examen"]], cle(e["matiere"]),
                       -(e["annee"] or 0), cle(e["detail"])),
    )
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
        "const SERIES_BIENTOT=" + js_ligne(bientot) + ";\n"
        "const FIL_CATALOGUE=[\n" + ",\n".join(js_ligne(e) for e in catalogue) + ("\n" if catalogue else "") + "];\n"
        "const SUJETS_FILIERES=[\n" + ",\n".join(js_ligne(o) for o in ventes) + ("\n" if ventes else "") + "];\n"
    )
    ecrire_si_change(SORTIE_FILIERES, texte)
    print("%d ligne(s) de catalogue filières, dont %d sujet(s) en vente" % (len(catalogue), len(ventes)))




def main():
    complet = L.scanner(RACINE)
    payants = [d for d in complet["docs"] if d["acces"] == "payant"]
    scan = dict(complet, docs=[d for d in complet["docs"] if d["acces"] == "gratuit"])  # ce qui devient public
    generer_documents(scan, payants)
    aj = generer_ajouts(scan, payants)
    n_urls = generer_sitemap(scan)
    generer_filieres()
    kinds = {}
    for d in scan["docs"]:
        kinds[d["kind"]] = kinds.get(d["kind"], 0) + 1
    print("\n%d document(s) gratuit(s), %d document(s) payant(s), %d fiche(s), %d fichier(s) écarté(s) (expliqués dans documents.json), %d épreuve(s) pour l'examen blanc, %d URL(s) dans le sitemap"
          % (len(scan["docs"]), len(payants), len(scan["fiches"]), len(scan["ecartes"]), len(aj), n_urls))
    if payants:
        print("::warning::%d document(s) payant(s) sont dans le dépôt public : ils ne sont ni listés ni téléchargeables depuis le site, mais restent accessibles par leur adresse GitHub. Déplace-les hors du dépôt (voir rapport-depot.md)." % len(payants))
    print("types :", kinds)
    nd = [d for d in scan["docs"] if d["sr_src"] == "aucune"]
    if nd:
        print("%d document(s) sans série détectée : classés « %s » (visibles dans toutes les séries)" % (len(nd), L.NON_PRECISEE))
    resume = os.environ.get("GITHUB_STEP_SUMMARY")
    if resume and AVERTISSEMENTS:
        with open(resume, "a", encoding="utf-8") as f:
            f.write("### Points à corriger\n\n")
            for a in AVERTISSEMENTS:
                f.write("- " + a + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
