#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Régénère api/_catalogue.json à partir de catalogue-payant.csv.

Usage : python3 outils/maj-catalogue.py
À lancer après chaque ajout via admin-produits.html.
Les chemins « fichier » déjà saisis sont conservés.
"""
import json
import os
import re
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSV = os.path.join(RACINE, "catalogue-payant.csv")
AJOUTS = os.path.join(RACINE, "sujets-ajouts.js")
SORTIE = os.path.join(RACINE, "api", "_catalogue.json")


def lire_csv(chemin):
    lignes = []
    if not os.path.exists(chemin):
        return lignes
    with open(chemin, encoding="utf-8") as f:
        for brute in f:
            l = brute.rstrip("\n")
            if not l.strip() or l.lstrip().startswith("#"):
                continue
            c = l.split(";")
            while len(c) < 13:
                c.append("")
            if not c[0].strip():
                continue
            try:
                prix = int(float(c[8] or 200))
            except ValueError:
                prix = 200
            lignes.append({
                "id": c[0].strip(),
                "titre": c[1].strip(),
                "matiere": c[2].strip(),
                "classe": c[3].strip(),
                "type": c[7].strip(),
                "prix": prix,
                "vignette": c[10].strip(),
            })
    return lignes


def lire_ajouts(chemin):
    """Récupère les produits de sujets-ajouts.js absents du CSV."""
    if not os.path.exists(chemin):
        return []
    with open(chemin, encoding="utf-8") as f:
        texte = f.read()
    m = re.search(r"const SUJETS_PAYANTS\s*=\s*(\[.*?\]);", texte, re.S)
    if not m:
        return []
    try:
        produits = json.loads(m.group(1))
    except json.JSONDecodeError:
        return []
    sortie = []
    for p in produits:
        sortie.append({
            "id": str(p.get("id", "")).strip(),
            "titre": str(p.get("titre", "")).strip(),
            "matiere": str(p.get("matiere", "")).strip(),
            "classe": str(p.get("classe", "")).strip(),
            "type": str(p.get("type", "")).strip(),
            "prix": int(p.get("prix", 200) or 200),
            "vignette": str(p.get("vignette", "")).strip(),
        })
    return sortie


def main():
    anciens = {}
    if os.path.exists(SORTIE):
        with open(SORTIE, encoding="utf-8") as f:
            for a in json.load(f):
                anciens[a["id"]] = a

    produits = {}
    for p in lire_csv(CSV) + lire_ajouts(AJOUTS):
        if not p["id"]:
            continue
        produits[p["id"]] = p

    catalogue = []
    for p in sorted(produits.values(), key=lambda x: (x["matiere"], x["titre"])):
        vieux = anciens.get(p["id"], {})
        catalogue.append({
            "id": p["id"],
            "titre": p["titre"],
            "prix": p["prix"],
            "matiere": p["matiere"],
            "classe": p["classe"],
            "type": p["type"],
            "vignette": p["vignette"],
            # on ne perd jamais un chemin déjà saisi
            "fichier": vieux.get("fichier", "") or "",
        })

    os.makedirs(os.path.dirname(SORTIE), exist_ok=True)
    with open(SORTIE, "w", encoding="utf-8") as f:
        json.dump(catalogue, f, ensure_ascii=False, indent=1)
        f.write("\n")

    remplis = sum(1 for c in catalogue if c["fichier"])
    print(f"{len(catalogue)} produits écrits dans api/_catalogue.json "
          f"({remplis} avec un PDF relié).")
    if len(catalogue) < len(anciens):
        manquants = set(anciens) - {c["id"] for c in catalogue}
        print("Attention, produits retirés : " + ", ".join(sorted(manquants)), file=sys.stderr)


if __name__ == "__main__":
    main()
