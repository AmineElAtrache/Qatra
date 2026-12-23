# Manifeste de livraison — Qatra / Prithvi

État observé le 23 décembre 2026. Les livraisons hors dépôt se trouvent sous `../Qatra-Team-Delivery/`; les quatre répertoires scientifiques sont sous `../model/`. Vérifier l’empreinte et l’intégrité à la réception d’un transfert. Aucun secret n’est à inclure.

## A. Fichiers à versionner sur GitHub

La branche source est `seat/satellite-final-prithvi`. Versionner les éléments de code, tests et documentation déjà suivis par Git :

- Backend : `backend/app/`, migrations Alembic dont `backend/alembic/versions/0007_prithvi_analyses.py`, dépendances et tests ciblés (autorisation, persistance, API Prithvi, PDF, raster et Ask Qatra).
- Frontend : `web/src/`, `web/tests/`, `web/package.json`, `web/package-lock.json`, configurations TypeScript/Next.js et tests farmer workflow.
- Service : `services/prithvi/app/`, `services/prithvi/config/`, Dockerfiles et listes de dépendances/test.
- XAI spectral, CLI d’évaluation reproductible, tests associés, contrat des artefacts et rapport scientifique.
- Compose, `.gitignore`, documentation API/intégration et guides de livraison.
- `docker-compose.gee.yml` : configuration réutilisable de montage Earth Engine sans secrets. Il était auparavant ignoré; il est maintenant ré-inclus explicitement dans Git.
- Petits résultats de recherche approuvés : JSON versionnés et courbes PNG dans `services/prithvi/evaluation/v1/agri001_v1_retry/` et `services/prithvi/evaluation/v1/ma001_v1/`, ainsi que figures scientifiques compactes documentées. Ces résultats ne sont pas des observations utilisateur.

La source des résultats de benchmark et les limites sont dans `services/prithvi/docs/SCIENTIFIC_EVALUATION_REPORT.md`. Ne pas ajouter avec une commande générale les fichiers non suivis privés ou générés. À l’inspection, le code préexistant est suivi et sans modification locale. Cette passe ajoute les deux guides, `.gitignore`, et rend `docker-compose.gee.yml` versionnable car il ne contient que la configuration de montage.

## B. Fichiers à partager dans Google Drive

Dossier partagé prévu : `../Qatra-Team-Delivery/` (copie d’équipe sur Drive). Tailles obtenues avec `Get-Item` pour les deux archives et somme des fichiers pour les jeux de données.

| Élément | Emplacement actuel | Taille constatée | Rôle | Nécessité |
|---|---|---:|---|---|
| `prithvi-images.tar` | `../Qatra-Team-Delivery/prithvi-images.tar` | 1 615 932 416 octets (≈1,62 Go) | Images `qatra-prithvi-api:latest` et `qatra-prithvi-model:latest`; `docker load -i prithvi-images.tar` | Recommandé pour éviter une construction/téléchargement lourd |
| `prithvi-model-cache.tar.gz` | `../Qatra-Team-Delivery/prithvi-model-cache.tar.gz` | 118 099 966 octets (≈118 Mo) | Cache Hugging Face pour démarrage sans téléchargement du poids | Optionnel si accès HF autorisé; recommandé pour installation hors ligne |
| `data_agri_001_dynamic_20261219_173340` | `../model/` | 12 711 764 octets, 21 fichiers | Scènes HLS/métadonnées AGRI-001 | Requis pour reproduire ce benchmark |
| `results_agri_001_dynamic_20261219_173750` | `../model/` | 7 181 127 octets, 24 fichiers | Résultats, embeddings historiques et rasters AGRI-001 | Requis pour reproduire proxy/injection à partir de sorties réelles |
| `data_dynamic_MA001_20261219_171901` | `../model/` | 5 613 974 octets, 11 fichiers | Scènes HLS/métadonnées MA-001 | Requis pour reproduire ce benchmark |
| `results_dynamic_MA001_20261219_172326` | `../model/` | 3 783 711 octets, 24 fichiers | Résultats, embeddings historiques et rasters MA-001 | Requis pour reproduire proxy/injection à partir de sorties réelles |
| Rapport XAI/évaluation académique | `services/prithvi/docs/SCIENTIFIC_EVALUATION_REPORT.md` (copie Git canonique) | Fichier léger du dépôt | Méthodes, chiffres versionnés, figures et limites | Git suffit; copie Drive facultative pour lecteurs sans checkout |

Les quatre jeux sont environ 25 Mo au total (fichiers visibles, avant éventuelle compression Drive). La livraison d’équipe doit conserver les dossiers complets, pas seulement les PNG: les embeddings `.npy`, rapports, masques et GeoTIFF sont utilisés par les évaluations. Les anciennes expériences hors de ces quatre dossiers sont facultatives. Les analyses de parcelles privées et les bases PostgreSQL ne font pas partie du paquet de benchmark.

## C. Fichiers qui doivent rester privés

- `.env` et tous les secrets applicatifs; clé JWT et secrets API.
- Identifiants Google Cloud, comptes de service, OAuth Earth Engine et clés/tokens Hugging Face.
- Clés Copernicus, Gemini/Grok/Ollama, Telegram ou autre fournisseur.
- Sauvegardes PostgreSQL contenant utilisateurs, parcelles, géométries, historiques, tokens ou données de contact.
- Rapports, rasters, PDF et XAI d’une parcelle/personne, notamment `MA004-report.json` s’il contient des données privées.
- Identifiants locaux/distants de job si leur association permet de retrouver une analyse protégée.

Ne pas inclure ces éléments dans le dépôt, les archives d’images, le cache de modèle ou les jeux scientifiques partagés. Un résultat de scan automatisé n’autorise pas le partage d’un rapport de parcelle.

## D. Fichiers générés à exclure de Git

- `node_modules/`, `.next/`, caches npm, environnements Python (`.venv/`, `venv/`).
- `__pycache__/`, `.pytest_cache/`, répertoires pytest temporaires, caches de modèle/Hugging Face, poids `.safetensors`, `.pt`, `.pth`, `.ckpt`.
- Archives de Docker/cache (`*.tar`, `*.tar.gz`), sorties et caches volumineux non validés.
- `web/tsconfig.tsbuildinfo`, logs locaux, fichiers temporaires.
- `MA004-report.json`, dumps/sauvegardes DB (`*.dump`, `*.backup`, `*.sql.gz`, SQLite), secrets et rapports utilisateur privés.
- `docker-compose.local.yml` de cet environnement, exclu par `.git/info/exclude` car il référence des volumes/réseaux nommés localement; il n’est pas nécessaire au compose portable de l’équipe.

Les JSON/PNG versionnés dans `services/prithvi/evaluation/v1/` sont des livrables scientifiques légers : ne pas les ignorer avec une règle globale de `*.json` ou `*.png`. Les sources, tests et migration 0007 restent suivis par Git.

