#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Remplace l'ancien domaine GitHub Pages par le domaine Vercel partout dans le site.

Usage :
    python3 outils/remplacer-liens.py --verifier      # montre ce qui changerait
    python3 outils/remplacer-liens.py                 # applique
    python3 outils/remplacer-liens.py --domaine https://mon-domaine.com

Fichiers touchés : .html, .js, .json, .xml, .txt, .webmanifest (pas les PDF).
"""
import argparse
import os
import re
import sys

ANCIENS = [
    "https://lordgaithan76-afk.github.io/archive-sujets",
    "http://lordgaithan76-afk.github.io/archive-sujets",
    "lordgaithan76-afk.github.io/archive-sujets",
]
EXTENSIONS = {".html", ".js", ".json", ".xml", ".txt", ".webmanifest", ".md"}
IGNORE = {".git", "node_modules", "api", "filigranes"}


def fichiers(racine):
    for dossier, sous, noms in os.walk(racine):
        sous[:] = [d for d in sous if d not in IGNORE]
        for n in noms:
            if os.path.splitext(n)[1].lower() in EXTENSIONS:
                yield os.path.join(dossier, n)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--domaine", default="https://archive-sujets.vercel.app")
    p.add_argument("--verifier", action="store_true", help="ne rien écrire, seulement compter")
    args = p.parse_args()

    racine = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    nouveau = args.domaine.rstrip("/")
    total_fichiers = 0
    total_liens = 0

    for chemin in sorted(fichiers(racine)):
        with open(chemin, encoding="utf-8") as f:
            texte = f.read()
        avant = texte
        for ancien in ANCIENS:
            texte = texte.replace(ancien, nouveau)
        if texte == avant:
            continue
        n = avant.count("lordgaithan76-afk.github.io/archive-sujets")
        rel = os.path.relpath(chemin, racine)
        total_fichiers += 1
        total_liens += n
        print(f"{'~' if args.verifier else '✓'} {rel} — {n} lien(s)")
        if not args.verifier:
            with open(chemin, "w", encoding="utf-8") as f:
                f.write(texte)

    verbe = "à remplacer" if args.verifier else "remplacés"
    print(f"\n{total_liens} lien(s) {verbe} dans {total_fichiers} fichier(s) → {nouveau}")
    if args.verifier and total_liens:
        print("Relance sans --verifier pour appliquer.")


if __name__ == "__main__":
    main()
