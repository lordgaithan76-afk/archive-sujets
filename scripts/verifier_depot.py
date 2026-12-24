#!/usr/bin/env python3
"""Archive.Sujets : contrôle qualité du dépôt (rapport-depot.md).

Contrôles :
  1. Tous les PDF/images sont repris dans documents.json (fichier invisible = erreur).
  2. Chaque référence de page (html, js, json, xml) pointe vers un fichier existant.
  3. Aucun document payant n'est référencé en public (fuites dans pages, JSON, sitemap, aperçus).
  4. Anomalies de nommage / rangement (casse, accents NFD, espaces, préfixes, dossiers atypiques,
     sans extension, archives) + doublons de contenu : section dédiée du rapport.
  5. Vignettes payantes (apercus-payants/) présentes ; pages des recueils marquées « à vérifier ».
  6. Liens cassés réels seulement : les noms de base des fiches (ex. « corrige_CD_..._p1.jpg »)
     sont résolus dans l'arborescence fiches/ avant d'être déclarés cassés.

Le rapport est régénéré à chaque exécution (écriture déterministe, tri stable).
Code de sortie : 0 si rien de bloquant, 1 sinon (un avertissement ne bloque pas le site).
"""
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

import depot_lib as L

RACINE = L.RACINE
SORTIE = RACINE / "rapport-depot.md"
PAGES = ["index.html", "bientot.html", "examen-blanc.html", "fiches.html", "moteur-demande.html",
         "plan-revision.html", "quiz.html", "filieres.html", "verif.html", "mentions-legales.html",
         "admin-produits.html"]
TECH = ["documents.json", "sujets.js", "sujets-ajouts.js", "bientot.js", "apercus-payants.js",
        "matieres-bientot.js", "filieres-data.js", "questions.js", "verif.html", "sw.js", "sitemap.xml"]
# Fichiers qui ne doivent JAMAIS contenir le chemin public d'un document payant.
FICHIERS_PUBLICS = ["documents.json", "sujets-ajouts.js", "sitemap.xml", "index.html", "examen-blanc.html",
                    "plan-revision.html", "bientot.html", "filieres.html", "fiches.html",
                    "moteur-demande.html", "quiz.html", "apercus-payants.js", "matieres-bientot.js"]
RE_DOC = re.compile(r"""["'`]([^"'`<>\n\\]{1,260}?\.(?:pdf|jpg|jpeg|png|webp))["'`]""", re.I)
RE_HREF = re.compile(r'href=["\']([^"\'#]+)["\']', re.I)
RE_SRC = re.compile(r'(?:src|data-src)=["\']([^"\'#]+)["\']', re.I)
RE_VIGNETTE = re.compile(r'"vignette"\s*:\s*"([^"]+)"')


def lire(chemin):
    try:
        return Path(chemin).read_text(encoding="utf-8")
    except Exception:
        return ""


def ecrire(texte):
    ancien = SORTIE.read_text(encoding="utf-8") if SORTIE.exists() else None
    if ancien != texte:
        SORTIE.write_text(texte, encoding="utf-8", newline="\n")


def main():
    complet = L.scanner(RACINE)
    fichier = {p for p, _ in L.lister(RACINE)}
    data = json.loads((RACINE / "documents.json").read_text(encoding="utf-8"))
    docs_publics = {d["f"] for d in data.get("docs", [])}
    payants = [d for d in complet["docs"] if d["kind"] in L.KINDS_PAYANTS]
    payant_chemins = {d["f"] for d in payants}
    problemes, avertissements, fuites = [], [], []

    # ---- 1. invisibles : PDF/images non repris dans le JSON public
    visibles = set(docs_publics) | {f["f"] for f in data.get("fiches", [])}
    invisibles = sorted(p for p, _ in L.lister(RACINE)
                        if os.path.splitext(p)[1].lower() in {".pdf", ".jpg", ".jpeg", ".png", ".webp"}
                        and p not in visibles and p not in payant_chemins
                        and not L.est_ressource_site(p) and not L.est_capture(p.split("/")[-1])
                        and not any(e["f"] == p for e in data.get("rejets", [])))
    for p in invisibles:
        problemes.append("FICHIER INVISIBLE : `%s` présent sur GitHub mais absent de documents.json" % p)

    # ---- 2. références internes cassées (avec résolution des noms de base des fiches)
    fiche_basename = {}
    for p in fichier:
        if p.startswith("fiches/") or p.startswith("apercus-payants/"):
            fiche_basename.setdefault(p.split("/")[-1].lower(), p)
        elif re.fullmatch(r"fiche-.*\.(?:jpg|jpeg|png|webp)", p.split("/")[-1], re.I):
            fiche_basename.setdefault(p.lower(), p)

    def existe(ref):
        if ref.startswith("http") or ref.startswith("data:"):
            return True
        ref = ref.split("#")[0].split("?")[0]
        ref = L.chemin_depuis_url(ref)
        ref = ref[2:] if ref.startswith("./") else ref
        if ref in fichier:
            return True
        base = ref.split("/")[-1]
        if base in fiche_basename:
            return True
        return False

    def propre(ref, page):
        if not ref or ref in {".", "./", "/", "#"}:
            return False
        if "${" in ref or ".replace(" in ref or "encodeURI" in ref:
            return False
        if page == "admin-produits.html":
            # texte d'aide du formulaire, pas un lien
            return False
        return True

    pages_controlees = 0
    for page in PAGES:
        if page not in fichier:
            problemes.append("PAGE MANQUANTE : %s" % page)
            continue
        pages_controlees += 1
        texte = lire(RACINE / page)
        refs = RE_HREF.findall(texte) + RE_SRC.findall(texte) + RE_DOC.findall(texte)
        for ref in refs:
            if not propre(ref, page):
                continue
            if ref.startswith("http") or ref.startswith("data:"):
                continue
            if not existe(ref):
                problemes.append("LIEN CASSÉ dans %s : « %s » : fichier introuvable dans le dépôt" % (page, ref))

    # liens réels portés par les données générées (PDF gratuits et images)
    donnees = [("documents.json", data.get("docs", []), "f"),
               ("documents.json", data.get("fiches", []), "f")]
    texte_ajouts = lire(RACINE / "sujets-ajouts.js")
    for lien in re.findall(r'"lien"\s*:\s*"([^"]+)"', texte_ajouts):
        donnees.append(("sujets-ajouts.js", [{"f": lien}], "f"))
    for page, objets, champ in donnees:
        for o in objets:
            ref = o.get(champ, "")
            if ref and not existe(ref):
                problemes.append("LIEN CASSÉ dans %s : « %s » : fichier introuvable dans le dépôt" % (page, ref))

    # ---- 3. fuites de documents payants
    for page in FICHIERS_PUBLICS:
        if page not in fichier:
            continue
        texte = lire(RACINE / page)
        for f in sorted(payant_chemins):
            if L.url_fichier(f) in texte or f in texte:
                fuites.append("FUITE PAYANTE : %s référence « %s » (à retirer de la version publique)" % (page, f))
    problemes += fuites

    # ---- 4. anomalies de nommage et doublons
    anomalies = sorted(complet.get("anomalies", []), key=lambda a: (a["type"], a["f"]))
    doublons = sorted((e for e in complet["ecartes"] if e.get("cat") == "doublon"),
                      key=lambda e: e["f"])

    # ---- 5. vignettes et pages des recueils
    apercus_manquants, pages_a_verifier = [], []
    if (RACINE / "apercus-payants.js").exists():
        js = lire(RACINE / "apercus-payants.js")
        for v in RE_VIGNETTE.findall(js):
            if not (RACINE / "apercus-payants" / v).exists():
                apercus_manquants.append(v)
        for m in re.finditer(r'"pages_a_verifier"\s*:\s*true[^\}]*"titre"\s*:\s*"([^"]+)"', js):
            pages_a_verifier.append(m.group(1))

    # ---- statistiques du rapport
    types = defaultdict(int)
    for d in data.get("docs", []):
        types[d.get("kind", "?")] += 1
    par_serie = defaultdict(int)
    for d in data.get("docs", []):
        for s in d.get("sr", []):
            par_serie[s] += 1
    sans_serie = [d for d in data.get("docs", []) if d.get("sr_src") == "aucune"]
    notes = [d for d in data.get("docs", []) if d.get("notes")]
    sans_corrige = [d for d in data.get("docs", [])
                     if d.get("exam") and not d.get("corrige") and d.get("acces") == "gratuit"]
    n_techniques = sum(1 for p in complet["techniques"])
    n_ecartes = len(complet["ecartes"])
    n_fiches = len(data.get("fiches", []))
    n_pdf_publics = len(data.get("docs", []))
    if payant_chemins:
        avertissements.append(
            "⚠ %d document(s) PAYANT(S) sont dans le dépôt public : le site ne les propose pas en "
            "téléchargement, mais n'importe qui peut les ouvrir avec leur adresse GitHub. Pour les "
            "vendre, déplace-les hors du dépôt (téléphone ou Drive privé) et envoie-les par WhatsApp "
            "après paiement. Leur ligne dans catalogue-payant.csv les garde en vente PDF retiré."
            % len(payant_chemins))
    if apercus_manquants:
        avertissements.append("⚠ vignette(s) absente(s) dans apercus-payants/ : %s (dépose l'image ou vide la colonne « vignette »)"
                               % ", ".join(sorted(set(apercus_manquants))))
    if pages_a_verifier:
        avertissements.append("⚠ %d recueil(s) dont le nombre de pages n'est pas confirmé : vérifie sur la couverture et renseigne la colonne « pages » du CSV."
                              % len(pages_a_verifier))

    # ---- rédaction du rapport (déterministe)
    LIGNES = []
    a = LIGNES.append
    a("# Rapport du dépôt Archive.Sujets")
    a("")
    a("## Verdict")
    a("")
    a("**%d problème(s) : %d fichier(s) invisible(s), %d lien(s) cassé(s), %d fuite(s) payante(s).**"
      % (len(problemes), len(invisibles),
         len([p for p in problemes if p.startswith("LIEN CASSÉ")]), len(fuites)))
    a("")
    a("| Contrôle | Résultat |")
    a("|---|---|")
    a("| Fichiers dans le dépôt (hors .git / .github) | %d |" % len(fichier))
    a("| Documents PDF gratuits publiés | %d |" % n_pdf_publics)
    a("| Documents payants (catalogue 200 F, sans lien) | %d |" % len(payants))
    a("| Fiches (images) publiées | %d |" % n_fiches)
    a("| Fichiers écartés avec raison (doublons, captures, archives…) | %d |" % n_ecartes)
    a("| Anomalies de nommage / rangement signalées | %d |" % len(anomalies))
    a("| Fichiers techniques du site (html, js, json…) | %d |" % n_techniques)
    a("| Fichiers invisibles sur le site | %d |" % len(invisibles))
    a("| Liens cassés | %d |" % len([p for p in problemes if p.startswith("LIEN CASSÉ")]))
    n_epreuves_blanc = len(sans_corrige) + len([d for d in data.get("docs", []) if d.get("corrige")])
    a("| Épreuves gratuites dans l'examen blanc | %d |" % n_epreuves_blanc)
    a("| Pages et scripts contrôlés | %d |" % pages_controlees)
    a("| URL dans le sitemap | %d |" % len(re.findall(r"<loc>", lire(RACINE / "sitemap.xml"))))
    a("")
    a("## Problèmes à corriger")
    a("")
    if problemes:
        for p in sorted(problemes):
            a("- " + p)
    else:
        a("- Aucun : tous les fichiers sont couverts et toutes les références fonctionnent.")
    a("")
    a("## Avertissements")
    a("")
    if avertissements:
        for w in avertissements:
            a("- " + w)
    else:
        a("- Aucun.")
    a("")
    a("## Anomalies de nommage et de rangement")
    a("")
    a("Ces fichiers sont quand même classés et visibles ; les anomalies facilitent le rangement futur.")
    a("")
    if anomalies:
        a("| Fichier | Type | Constat |")
        a("|---|---|---|")
        for an in anomalies:
            a("| `%s` | %s | %s |" % (an["f"], an["type"], an["raison"]))
    else:
        a("- Aucune anomalie détectée.")
    a("")
    a("## Doublons (même contenu exact)")
    a("")
    if doublons:
        a("| Copie masquée | Conservée |")
        a("|---|---|")
        for e in doublons:
            a("| `%s` | `%s` |" % (e["f"], e.get("doublon_de", "—")))
    else:
        a("- Aucun doublon.")
    a("")
    a("## Types de documents")
    a("")
    a("| Type | Nombre |")
    a("|---|---|")
    for t in sorted(types, key=lambda k: -types[k]):
        a("| %s | %d |" % (t, types[t]))
    a("")
    a("## Documents par série (un document peut compter dans plusieurs séries)")
    a("")
    a("| Série | Documents |")
    a("|---|---|")
    for s in sorted(par_serie, key=lambda k: -par_serie[k]):
        a("| %s | %d |" % (s, par_serie[s]))
    a("")
    a("## Série non détectée (visibles dans TOUTES les séries et sous « Non précisée »)")
    a("")
    a("Pour les ranger dans une série précise, renomme le fichier avec la série (ex. `C-D_BAC_maths_Titre.pdf`).")
    a("")
    for d in sans_serie:
        a("- `%s`" % d["f"])
    a("")
    a("## Lectures à vérifier")
    a("")
    if notes:
        for d in notes:
            a("- `%s` : %s" % (d["f"], " ; ".join(d["notes"])))
    else:
        a("- Aucune lecture ambiguë.")
    a("")
    a("## Pages des recueils à vérifier")
    a("")
    if pages_a_verifier:
        for t in pages_a_verifier:
            a("- %s : nombre de pages non renseigné" % t)
    else:
        a("- Tous les recueils ont un nombre de pages renseigné.")
    a("")
    a("## Fichiers écartés (aucun n'est perdu : il reste sur GitHub)")
    a("")
    a("| Fichier | Raison |")
    a("|---|---|")
    for e in sorted(complet["ecartes"], key=lambda e: e["f"]):
        a("| `%s` | %s |" % (e["f"], e["raison"]))
    a("")
    a("## Documents payants (vendus via WhatsApp, 200 FCFA)")
    a("")
    a("Types vendus : recueil, sujet-corrige, corrige-examen. Aucun aperçu PDF ni lien de téléchargement public.")
    a("")
    for d in sorted(payants, key=lambda x: x["f"]):
        a("- `%s` (%s)" % (d["f"], d["kind"]))
    a("")
    a("<details><summary>Épreuves gratuites sans corrigé en ligne (%d) : l'examen propose « Voir le corrigé sur WhatsApp »</summary>"
      % len(sans_corrige))
    a("")
    for d in sorted(sans_corrige, key=lambda x: x["f"]):
        a("- `%s`" % d["f"])
    a("")
    a("</details>")
    a("")

    ecrire("\n".join(LIGNES) + "\n")
    print("rapport : %d problème(s), %d anomalie(s), %d doublon(s), %d document(s) payant(s)"
          % (len(problemes), len(anomalies), len(doublons), len(payants)))
    return 1 if problemes else 0


if __name__ == "__main__":
    sys.exit(main())
