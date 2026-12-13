#!/usr/bin/env python3
"""Archive.Sujets : audit complet du dépôt -> rapport-depot.md

Contrôle, sans rien modifier d'autre que le rapport :
  1. chaque PDF / image du dépôt est soit publié (documents.json), soit écarté AVEC une raison écrite ;
  2. documents.json, sujets-ajouts.js, sitemap.xml sont à jour et ne pointent que vers des fichiers existants ;
  3. toutes les pages et tous les scripts du site (html, js, manifest, service worker) ne référencent
     aucun fichier absent (respect des majuscules, des accents, de la normalisation Unicode) ;
  4. chaque nom de fichier produit une URL valide (espaces, accents, &, #, ?, %, parenthèses).

Code de sortie : 0 = tout est bon, 1 = au moins un problème (le rapport dit lequel).
Lancer : python3 verifier_depot.py
"""
import json
import os
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter
from urllib.parse import unquote

import depot_lib as L

RACINE = L.RACINE
RAPPORT = RACINE / "rapport-depot.md"

EXT_DOC_RE = r"pdf|jpe?g|png|webp|zip"
EXT_SITE_RE = r"html?|js|mjs|css|webmanifest|json|ico|svg|xml|txt"
RE_DOC = re.compile(r"""["'`]([^"'`<>\n\\]{1,260}?\.(?:%s))["'`]""" % EXT_DOC_RE, re.I)
RE_ATTR = re.compile(r"""(?:href|src)\s*=\s*["']([^"'#?<>]{1,200}?\.(?:%s))(?:[?#][^"']*)?["']""" % EXT_SITE_RE, re.I)
RE_PRE = re.compile(r"""["']([A-Za-z0-9_\-./]{1,80}\.(?:%s))["']""" % EXT_SITE_RE)
RE_FETCH = re.compile(r"""fetch\(\s*["']([^"'?#]{1,200}\.(?:%s))(?=["'?#])""" % EXT_SITE_RE, re.I)


def nfc(s):
    return unicodedata.normalize("NFC", s)


def lire_const(brut, nom):
    """Lit le tableau JSON écrit après « const NOM= » dans un fichier .js généré."""
    i = brut.index("const %s=" % nom)
    debut = brut.index("[", i)
    fin = brut.index("\n];", debut) + 2
    return json.loads(brut[debut:fin])


def local(ref):
    """Référence -> chemin local à contrôler, ou None si ce n'est pas un fichier du dépôt."""
    r = ref.strip()
    if not r or re.match(r"(https?:|//|data:|mailto:|tel:|blob:|#)", r, re.I):
        return None
    if "${" in r or "{{" in r or r.startswith(("/", "_", ".")):  # fragments de code comme "_corrige.pdf"
        return None
    if "%" in r and re.search(r"%[0-9A-Fa-f]{2}", r):
        r = unquote(r)
    while r.startswith("./"):
        r = r[2:]
    return r or None


def main():
    problemes, avertissements = [], []
    scan = L.scanner(RACINE, avec_dates=False)
    tous = [p for p, _ in L.lister(RACINE)]
    exact = set(tous)
    nfc_map = {}
    for p in tous:
        nfc_map.setdefault(nfc(p), []).append(p)
    bas_map = {}
    for p in tous:
        bas_map.setdefault(nfc(p).lower(), []).append(p)

    def existe(ref):
        """(ok, message) : contrôle exact, puis explique les quasi-correspondances."""
        if ref in exact:
            return True, ""
        if nfc(ref) in nfc_map:
            return False, "existe mais avec une écriture Unicode différente (accents composés/décomposés) : « %s »" % nfc_map[nfc(ref)][0]
        if nfc(ref).lower() in bas_map:
            return False, "existe sous une autre casse : « %s » (GitHub Pages distingue majuscules et minuscules)" % bas_map[nfc(ref).lower()][0]
        return False, "fichier introuvable dans le dépôt"

    # ---------------------------------------------------- 1. comptabilité
    nb = {k: len(scan[k]) for k in ("docs", "fiches", "ecartes", "techniques")}
    total = len(tous)
    somme = sum(nb.values())
    if somme != total:
        problemes.append("Comptabilité : %d fichiers dans le dépôt mais %d classés (%s)" % (total, somme, nb))

    # ---------------------------------------------------- 2. documents.json
    publies = set()
    dj = None
    try:
        dj = json.loads((RACINE / "documents.json").read_text(encoding="utf-8"))
        publies = {d["f"] for d in dj.get("docs", [])} | {d["f"] for d in dj.get("fiches", [])}
    except Exception as e:
        problemes.append("documents.json illisible ou absent : %s (lance generer_sujets.py)" % e)
    payants = [d for d in scan["docs"] if d.get("acces") == "payant"]
    chemins_payants = {d["f"] for d in payants}
    gratuits = [d for d in scan["docs"] if d.get("acces") != "payant"]
    attendus = {d["f"] for d in gratuits} | {d["f"] for d in scan["fiches"]}
    invisibles = sorted(attendus - publies) if dj is not None else sorted(attendus)
    for f in invisibles:
        problemes.append("INVISIBLE : « %s » n'est pas dans documents.json (liste obsolète : relance generer_sujets.py)" % f)
    if dj is not None:
        for f in sorted(publies - attendus):
            ok, msg = existe(f)
            problemes.append("LIEN CASSÉ : documents.json cite « %s » : %s" % (f, msg or "n'est plus classé comme document"))
        for f in dj.get("existants", []):
            if f not in exact:
                problemes.append("LIEN CASSÉ : documents.json/existants cite « %s » qui n'existe plus" % f)

    # ---------------------------------------------------- 3. sujets-ajouts.js
    ajouts, vendus = [], []
    try:
        brut = (RACINE / "sujets-ajouts.js").read_text(encoding="utf-8")
        ajouts = lire_const(brut, "SUJETS_AJOUTS")
        vendus = lire_const(brut, "SUJETS_PAYANTS")
    except Exception as e:
        problemes.append("sujets-ajouts.js illisible ou absent : %s" % e)
    ids_vendus = {v.get("id") for v in vendus}
    for d in payants:
        if d["id"] not in ids_vendus:
            problemes.append("INVISIBLE : le document payant « %s » n'est pas dans le catalogue payant (sujets-ajouts.js obsolète : relance generer_sujets.py)" % d["f"])
    liens_aj = {a["lien"] for a in ajouts}
    for a in ajouts:
        ok, msg = existe(a["lien"])
        if not ok:
            problemes.append("LIEN CASSÉ : sujets-ajouts.js cite « %s » : %s" % (a["lien"], msg))
        if a.get("corrige") and a["corrige"] not in exact:
            problemes.append("LIEN CASSÉ : corrigé « %s » (de %s) introuvable" % (a["corrige"], a["lien"]))
    exam_attendus = {d["f"] for d in scan["docs"] if d["exam"]}
    for f in sorted(exam_attendus - liens_aj):
        problemes.append("ABSENT DE L'EXAMEN BLANC : « %s » est une épreuve mais n'est pas dans sujets-ajouts.js" % f)

    # ---------------------------------------------------- 3b. aucun lien vers un document payant
    def cite_payant(texte):
        return [p for p in chemins_payants if p in texte or L.url_fichier(p) in texte]
    for nom_fichier in ("documents.json", "sujets-ajouts.js", "sitemap.xml"):
        try:
            txt = (RACINE / nom_fichier).read_text(encoding="utf-8")
        except Exception:
            continue
        for p in sorted(cite_payant(txt)):
            problemes.append("FUITE : %s donne l'adresse du document payant « %s » (téléchargement gratuit possible)" % (nom_fichier, p))

    # ---------------------------------------------------- 4. sitemap.xml
    locs = []
    try:
        arbre = ET.parse(RACINE / "sitemap.xml")
        ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        locs = [u.find("s:loc", ns).text for u in arbre.getroot().findall("s:url", ns)]
    except Exception as e:
        problemes.append("sitemap.xml illisible ou invalide : %s" % e)
    chemins_sitemap = set()
    for loc in locs:
        if not loc.startswith(L.BASE_URL):
            problemes.append("sitemap.xml : URL hors du site : %s" % loc)
            continue
        reste = loc[len(L.BASE_URL):]
        if reste == "":
            continue
        chemin = unquote(reste)
        chemins_sitemap.add(chemin)
        if L.url_fichier(chemin) != reste:
            problemes.append("sitemap.xml : URL mal encodée : %s" % loc)
        ok, msg = existe(chemin)
        if not ok:
            problemes.append("LIEN CASSÉ : sitemap.xml cite « %s » : %s" % (chemin, msg))
    if len(locs) != len(set(locs)):
        avertissements.append("sitemap.xml contient des URL en double")
    for f in sorted(attendus - chemins_sitemap):
        problemes.append("ABSENT DU SITEMAP : « %s »" % f)

    # ---------------------------------------------------- 5. pages et scripts du site
    refs_mortes = []
    pages = [p for p in scan["techniques"] if os.path.splitext(p)[1].lower() in (".html", ".htm", ".js", ".mjs", ".webmanifest")
             and not p.startswith("fiches/") and not p.startswith("pdf.")]  # pdf.min.js / pdf.worker.min.js = bibliothèque minifiée, hors audit
    for p in pages:
        try:
            txt = (RACINE / p).read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        for q in sorted(cite_payant(txt)):
            problemes.append("FUITE : %s cite encore le document payant « %s » (retire cette ligne pour qu'il ne soit plus téléchargeable gratuitement)" % (p, q))
        trouves = set(RE_DOC.findall(txt)) | set(RE_ATTR.findall(txt)) | set(RE_FETCH.findall(txt))
        if p == "sw.js":
            trouves |= set(RE_PRE.findall(txt))
        for ref in sorted(trouves):
            cible = local(ref)
            if cible is None:
                continue
            ok, msg = existe(cible)
            if not ok:
                refs_mortes.append((p, ref, msg))
    for p, ref, msg in refs_mortes:
        problemes.append("LIEN CASSÉ dans %s : « %s » : %s" % (p, ref, msg))

    # ---------------------------------------------------- 6. noms de fichiers à risque
    risques = []
    for p in attendus | {e["f"] for e in scan["ecartes"] if e["cat"] == "doublon"}:
        nom = p.split("/")[-1]
        if any(c in nom for c in "#?%"):
            risques.append((p, "contient # ? ou % : le site les encode correctement, mais renomme-le si possible"))
        if unicodedata.normalize("NFC", p) != p:
            risques.append((p, "accents en écriture décomposée (NFD, fréquent depuis un Mac/iPhone) : renomme-le pour éviter un lien cassé"))
        if nom != nom.strip() or os.path.splitext(nom)[0] != os.path.splitext(nom)[0].rstrip():
            risques.append((p, "espace au début ou à la fin du nom"))
        if len(p) > 180:
            risques.append((p, "chemin très long (%d caractères)" % len(p)))
    casses = Counter(nfc(p).lower() for p in tous)
    for k, n in casses.items():
        if n > 1:
            risques.append((bas_map[k][0], "plusieurs fichiers ne diffèrent que par la casse : %s" % ", ".join(bas_map[k])))
    for p, r in sorted(risques):
        avertissements.append("« %s » : %s" % (p, r))
    if payants:
        avertissements.insert(0, "⚠ %d document(s) PAYANT(S) sont dans le dépôt public : le site ne les propose pas en téléchargement, mais n'importe qui peut les ouvrir avec leur adresse GitHub. Pour vraiment les vendre, déplace-les hors du dépôt (téléphone ou Drive privé) et envoie-les par WhatsApp après paiement. Leur ligne dans catalogue-payant.csv les garde en vente même une fois le PDF retiré du dépôt." % len(payants))

    # ---------------------------------------------------- rapport
    kinds = Counter(d["kind"] for d in scan["docs"])
    sans_serie = [d for d in scan["docs"] if d["sr_src"] == "aucune"]
    sans_matiere = [d for d in scan["docs"] if "matière non reconnue" in d.get("notes", [])]
    a_verifier = [(d["f"], n) for d in scan["docs"] for n in d.get("notes", []) if n != "matière non reconnue"]
    sans_corrige = [d for d in scan["docs"] if d["exam"] and not d.get("corrige")]
    par_serie = Counter(s for d in scan["docs"] for s in d["sr"] if s != L.NON_PRECISEE)

    L_ = []
    ajoute = L_.append
    ajoute("# Rapport du dépôt Archive.Sujets\n")
    cassés = [p for p in problemes if p.startswith("LIEN CASSÉ")]
    invis = [p for p in problemes if p.startswith("INVISIBLE")]
    ajoute("## Verdict\n")
    if not problemes:
        ajoute("**Tout est en ordre : 0 fichier invisible, 0 lien cassé.**\n")
    else:
        ajoute("**%d problème(s) : %d fichier(s) invisible(s), %d lien(s) cassé(s).**\n" % (len(problemes), len(invis), len(cassés)))
    ajoute("| Contrôle | Résultat |\n|---|---|")
    ajoute("| Fichiers dans le dépôt (hors .git / .github) | %d |" % total)
    ajoute("| Documents PDF gratuits publiés | %d |" % len(gratuits))
    ajoute("| Documents payants (catalogue 200 F, sans lien) | %d |" % len(payants))
    ajoute("| Fiches (images) publiées | %d |" % nb["fiches"])
    ajoute("| Fichiers écartés avec raison (doublons, icônes, archives…) | %d |" % nb["ecartes"])
    ajoute("| Fichiers techniques du site (html, js, json…) | %d |" % nb["techniques"])
    ajoute("| Fichiers invisibles sur le site | %d |" % len(invis))
    ajoute("| Liens cassés | %d |" % len(cassés))
    ajoute("| Épreuves disponibles dans l'examen blanc | %d |" % len(exam_attendus))
    ajoute("| Épreuves avec corrigé en ligne | %d |" % (len(exam_attendus) - len(sans_corrige)))
    ajoute("| Pages et scripts contrôlés | %d |" % len(pages))
    ajoute("| URL dans le sitemap | %d |\n" % len(locs))

    if problemes:
        ajoute("## Problèmes à corriger\n")
        for p in problemes:
            ajoute("- " + p)
        ajoute("")
    if avertissements:
        ajoute("## Avertissements\n")
        for a in avertissements:
            ajoute("- " + a)
        ajoute("")

    ajoute("## Types de documents\n")
    ajoute("| Type | Nombre |\n|---|---|")
    for k, v in sorted(kinds.items(), key=lambda x: -x[1]):
        ajoute("| %s | %d |" % (k, v))
    ajoute("")
    ajoute("## Documents par série (un document peut compter dans plusieurs séries)\n")
    ajoute("| Série | Documents |\n|---|---|")
    for k, v in sorted(par_serie.items(), key=lambda x: (-x[1], x[0])):
        ajoute("| %s | %d |" % (k, v))
    ajoute("| %s | %d |" % (L.NON_PRECISEE, len(sans_serie)))
    ajoute("")
    if sans_serie:
        ajoute("## Série non détectée (visibles dans TOUTES les séries et sous « %s »)\n" % L.NON_PRECISEE)
        ajoute("Pour les ranger dans une série précise, renomme le fichier avec la série (ex. `C-D_BAC_maths_Titre.pdf`).\n")
        for d in sans_serie:
            ajoute("- `%s`" % d["f"])
        ajoute("")
    if sans_matiere:
        ajoute("## Matière non reconnue (rangés dans « Autres matières »)\n")
        for d in sans_matiere:
            ajoute("- `%s`" % d["f"])
        ajoute("")
    if a_verifier:
        ajoute("## Lectures à vérifier\n")
        for f, n in a_verifier:
            ajoute("- `%s` : %s" % (f, n))
        ajoute("")
    if scan["ecartes"]:
        ajoute("## Fichiers écartés (aucun n'est perdu : il reste sur GitHub)\n")
        ajoute("| Fichier | Raison |\n|---|---|")
        for e in sorted(scan["ecartes"], key=lambda x: (x["cat"], x["f"])):
            ajoute("| `%s` | %s |" % (e["f"].replace("|", "\\|"), e["raison"].replace("|", "\\|")))
        ajoute("")
    if payants:
        ajoute("## Documents payants (vendus via WhatsApp)\n")
        ajoute("Types vendus : %s. Ils apparaissent dans le catalogue payant, sans aperçu ni téléchargement.\n" % ", ".join(sorted(L.KINDS_PAYANTS)))
        for d in payants:
            ajoute("- `%s` (%s)" % (d["f"], d["kind"]))
        ajoute("")
    if sans_corrige:
        ajoute("<details><summary>Épreuves sans corrigé en ligne (%d) : l'examen propose « Voir le corrigé sur WhatsApp »</summary>\n" % len(sans_corrige))
        for d in sans_corrige:
            ajoute("- `%s`" % d["f"])
        ajoute("\n</details>\n")

    texte = "\n".join(L_)
    ancien = RAPPORT.read_text(encoding="utf-8") if RAPPORT.exists() else None
    if ancien != texte:
        RAPPORT.write_text(texte, encoding="utf-8", newline="\n")
    print(texte.split("## Types de documents")[0])
    resume = os.environ.get("GITHUB_STEP_SUMMARY")
    if resume:
        with open(resume, "a", encoding="utf-8") as f:
            f.write(texte.split("## Types de documents")[0] + "\n")
    return 1 if problemes else 0


if __name__ == "__main__":
    sys.exit(main())
