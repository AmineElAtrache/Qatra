# Guide de reprise d’équipe — Qatra et Prithvi

Ce guide décrit la branche `seat/satellite-final-prithvi` et le déploiement local Windows observé le 23 décembre 2026. Les valeurs secrètes ne figurent pas dans ce document. Les résultats scientifiques restent expérimentaux.

## 1. Projet et architecture

Qatra aide les agriculteurs à suivre leurs parcelles. Le traitement Sentinel-2 existant fournit des indicateurs de végétation et d’humidité apparente. Le service expérimental Prithvi acquiert des images HLS via Google Earth Engine (GEE), compare les observations dans le temps et signale des changements inhabituels. Le rapport peut comparer ces signaux aux évolutions NDVI/NDMI, appliquer une ablation spectrale XAI et produire un PDF destiné à l’agriculteur. Les évaluations scientifiques AGRI-001 et MA-001 sont des expériences séparées, pas des scores calculés pour chaque parcelle. Ask Qatra peut répondre à partir des résultats autorisés.

Une alerte satellitaire n’est ni un diagnostic agronomique ni une recommandation d’arrosage. Les recommandations d’irrigation FAO-56 restent dans le moteur Qatra existant et sont indépendantes des anomalies Prithvi. Prithvi est préentraîné et gelé; aucune adaptation agricole de ses poids n’a été effectuée. Les zones Prithvi ont une résolution native d’environ 480 m et décrivent le contexte autour de la parcelle.

```mermaid
flowchart LR
  F[Agriculteur] --> W[Interface Qatra]
  W --> A[API Qatra authentifiée]
  A --> DB[(PostgreSQL : comptes, parcelles, jobs)]
  A --> S2[Service Sentinel-2]
  A --> P[Service Prithvi interne]
  P --> GEE[Google Earth Engine / HLS]
  P --> M[Poids Prithvi préentraînés et gelés]
  P --> ART[(Volume d’artefacts scientifiques)]
  A --> PDF[Rapport PDF et téléchargements autorisés]
  A --> ASK[Ask Qatra : contexte autorisé]
  P --> COMP[NDVI / NDMI comparatifs et XAI]
  P --> EVAL[CLI d’évaluation de recherche]
```

## 2. Prérequis

- Windows 10/11, PowerShell, Git et Docker Desktop avec le moteur Linux/Compose v2.
- Accès réseau au registre/périphériques externes au premier téléchargement; l’import des archives évite le téléchargement des images et du cache déjà exportés.
- Ressources mesurées dans l’environnement validé : limite Compose Prithvi de 4 GiB et 4 CPU; mémoire idle observée autour de 644–652 MiB, pic cumulatif de vie du conteneur 1126,88 MiB. Ce dernier n’est pas une mesure isolée d’un job.
- Recommandation estimée pour le poste : 8 Go de RAM et au moins 10 Go libres pour Docker, les images, le cache et les volumes. Les archives mesurent 1 615 932 416 octets (images) et 118 099 966 octets (cache compressé). Les analyses et journaux peuvent augmenter l’espace occupé.
- GEE : compte autorisé, projet Google Cloud avec Earth Engine activé et identifiant projet. Une identité OAuth persistante ou un compte de service autorisé est nécessaire selon le mode choisi. Le compose local fourni monte le répertoire OAuth en lecture seule.
- Sentinel-2 / Copernicus : renseigner les paramètres Copernicus si la configuration locale du service les requiert. Ask Qatra requiert une clé pour le fournisseur choisi (Gemini/Grok), ou un service Ollama local; le mode local est documenté dans `.env.example`.
- Hugging Face est contacté si le cache du modèle est absent et `HF_HUB_OFFLINE=0`. Aucun token n’est requis pour le dépôt public actuellement configuré.

Les quatre répertoires de données d’évaluation observés totalisent environ 25,0 Mo (taille des fichiers avant Docker), hors dépendances et autres sorties historiques.

## 3. Récupérer la bonne branche

Dépôt distant vérifié : `https://github.com/AmineElAtrache/Qatra.git`.

### Dépôt déjà cloné

Commencer par examiner `git status`. Sauvegarder ou committer les changements locaux avant de changer de branche. Pour les changements non commités, une sauvegarde possible est `git stash push -u -m "avant satellite-final-prithvi"`; vérifier ensuite `git stash list`. Ne pas écraser un travail local non sauvegardé.

```powershell
git fetch origin
git switch --track -c seat/satellite-final-prithvi origin/seat/satellite-final-prithvi
```

Si la branche locale existe déjà :

```powershell
git switch seat/satellite-final-prithvi
git status --short
git pull --ff-only origin seat/satellite-final-prithvi
```

Ne pas fusionner cette branche dans `main` pour la reprise de l’évaluation.

### Nouvelle installation

```powershell
git clone --branch seat/satellite-final-prithvi --single-branch https://github.com/AmineElAtrache/Qatra.git
Set-Location Qatra
git status --short
```

L’arbre de travail de livraison peut contenir du travail académique local non publié. Vérifier le dépôt partagé avant d’en déduire qu’un fichier non présent sur GitHub est supprimé.

## 4. Importer les images Docker

Récupérer `prithvi-images.tar` depuis le dossier Drive partagé `Qatra-Team-Delivery`, puis, depuis le dossier qui le contient :

```powershell
docker load -i .\prithvi-images.tar
docker image ls qatra-prithvi-api qatra-prithvi-model
```

L’archive inspectée contient `qatra-prithvi-api:latest` et `qatra-prithvi-model:latest`. L’image API dépend de l’image modèle comme base. Le service Prithvi n’expose pas de port Windows : l’API Qatra le contacte sur le réseau Compose à `http://prithvi:8090`.

Contrôle effectué sur `qatra-satellite-week5-prithvi-1` : le conteneur utilise le tag `qatra-prithvi-api:latest`, sain, et le tag pointe vers l’image chargée. Les empreintes SHA-256 des 17 fichiers Python/JSON sous `/app/app` et `/app/config` correspondent exactement aux fichiers actuels de `services/prithvi/app` et `services/prithvi/config`. Aucun décalage de source/code n’a été constaté pour ce contrôle. Les artefacts d’évaluation sont un montage séparé vers `/evaluation`.

Contrôle de contenu de livraison : les configurations Docker, le cache Hugging Face et les métadonnées texte des quatre jeux ciblés ont été examinés sans trouver de motif courant de token ou de clé privée. Le Dockerfile ne copie que dépendances publiques, code et configuration; les couches binaires lourdes n’ont pas fait l’objet d’une analyse exhaustive octet par octet. Ne pas traiter ce contrôle comme une autorisation de publier une base ou un rapport de parcelle.

Sans archive, la procédure complète peut télécharger/reconstruire les dépendances et le modèle de base. Depuis la racine Qatra, avec Docker disponible :

```powershell
docker build -f .\services\prithvi\Dockerfile.model -t qatra-prithvi-model:latest .\services\prithvi
docker compose -f .\docker-compose.yml -f .\docker-compose.prithvi.yml build prithvi
```

La première commande est lourde (PyTorch CPU, TerraTorch et bibliothèques géospatiales); elle n’est pas nécessaire après import des deux images. Le cache Hugging Face reste distinct des images.

## 5. Restaurer le cache du modèle

L’archive `prithvi-model-cache.tar.gz` correspond au volume `qatra-prithvi-cache`, monté à `/root/.cache/huggingface`. Ne restaurer que dans un volume neuf/vide. Si un volume existe, l’inspecter et le conserver; ne pas l’écraser ni le supprimer. Une sauvegarde existante du cache doit être faite avant toute restauration par-dessus.

```powershell
# Refuser la restauration si un volume portant ce nom existe déjà.
$existingCache = docker volume ls --format '{{.Name}}' | Where-Object { $_ -eq 'qatra-prithvi-cache' }
if ($existingCache) { throw "Le volume qatra-prithvi-cache existe déjà : ne pas le remplacer ni y extraire l’archive." }
docker volume create qatra-prithvi-cache
$delivery = (Resolve-Path ..\Qatra-Team-Delivery).Path
docker run --rm --network none `
  -v qatra-prithvi-cache:/root/.cache/huggingface `
  -v "${delivery}:/restore:ro" `
  qatra-prithvi-api:latest `
  python -c "import tarfile; tarfile.open('/restore/prithvi-model-cache.tar.gz','r:gz').extractall('/root/.cache/huggingface')"
docker run --rm --network none -v qatra-prithvi-cache:/root/.cache/huggingface:ro `
  qatra-prithvi-api:latest sh -c "find /root/.cache/huggingface/hub -maxdepth 4 -type f | head"
```

L’archive contient un cache pour `ibm-nasa-geospatial/Prithvi-EO-2.0-tiny-TL`; la référence `main` inscrite dans cette exportation est `335eadc2c45ad5abe7bd307223e1c48c5b60c41b`. Si aucun cache n’est restauré, `HF_HUB_OFFLINE=0` permet à la bibliothèque de récupérer le poids public au premier démarrage. Le démarrage peut alors prendre plusieurs minutes. `HF_HUB_OFFLINE=1` n’est adapté qu’après vérification du cache.

Le modèle déclaré par le service est `Prithvi-EO-2.0-tiny-TL`; le registre TerraTorch charge `prithvi_eo_v2_tiny_tl` avec `pretrained=True`. Le dépôt de cache observé est `ibm-nasa-geospatial/Prithvi-EO-2.0-tiny-TL`, révision `335eadc2c45ad5abe7bd307223e1c48c5b60c41b` dans l’export. `prithvi_config.json` conserve aussi `origin_url=https://huggingface.co/ibm-nasa-geospatial/Prithvi-EO-2.0-tiny`; consulter le registre et le cache si l’on change la stratégie de résolution. La configuration du modèle ordonne six canaux Blue, Green, Red, Narrow NIR, SWIR1, SWIR2 (étiquetés B02 à B07); le GeoTIFF HLS utilise `B2, B3, B4, B8A, B11, B12` plus un masque de validité qui sert au contrôle qualité. Architecture configurée : dimension d’embedding 192; 12 blocs, 3 têtes; patch 16×16 pixels source de 30 m, soit 480 m. Les poids ne sont pas ajustés sur les données agricoles. Le SHA de révision du cache ci-dessus n’est pas un SHA-256 des poids.

Le montage `PRITHVI_MODEL_DATA_DIR` vers `/model` est utilisé par les commandes de reproduction d’évaluation pour lire les données/résultats frères. Le pipeline d’inférence normal acquiert ses nouvelles images par GEE et charge les poids depuis le cache Hugging Face; il ne doit pas dépendre des jeux personnels de `../model`.

## 6. Configurer l’environnement

Copier `.env.example` en `.env`, puis remplir uniquement les valeurs propres à l’équipe. Ne pas committer `.env`.

```powershell
Copy-Item .env.example .env
notepad .env
```

Configuration locale illustrative (valeurs entre chevrons à remplacer, aucun secret fourni) :

```dotenv
PRITHVI_ENABLED=true
PRITHVI_DEVICE=cpu
PRITHVI_BASE_URL=http://prithvi:8090
PRITHVI_MODEL_DATA_DIR=../model
GEE_PROJECT_ID=<identifiant-projet-google-cloud>
GEE_EARTHENGINE_CREDENTIALS_DIR=C:/Users/<utilisateur>/.config/earthengine
LLM_config=gemini
API_KEY_gemini=<clé-personnelle-du-fournisseur>
```

`DATABASE_URL` et `REDIS_URL` sont remplacés par Compose à l’intérieur du conteneur API; les valeurs locales de `.env.example` servent au lancement hors Docker. Les autres options sont détaillées dans `.env.example`: Copernicus, JWT, CORS, délais et limites Prithvi, modèle Ask Qatra et notifications. Garder une clé JWT privée et stable pour un déploiement partagé. Ne jamais inscrire de secret dans une commande conservée dans l’historique PowerShell.

Chaque membre doit utiliser son propre projet/accès GEE. Installer le client Earth Engine dans son environnement si nécessaire, exécuter l’authentification Google selon les instructions GEE de l’équipe, puis placer le répertoire OAuth dans `GEE_EARTHENGINE_CREDENTIALS_DIR`. L’override `docker-compose.gee.yml` le monte en lecture seule à `/root/.config/earthengine`; il ne contient pas les identifiants. Les clés de compte de service, tokens Hugging Face et clés Ask Qatra ne sont pas à partager.

## 7. Base de données et migrations

Une nouvelle installation utilise un volume PostgreSQL neuf créé par Compose; l’API exécute `alembic upgrade head` dans sa commande de démarrage. Une base existante conserve ses données et les migrations manquantes sont appliquées par cette même commande : prévoir une sauvegarde et suivre la procédure d’équipe avant une mise à jour partagée. Ne pas supprimer un volume pour résoudre un décalage de migration.

La migration `0007_prithvi_analyses` crée les tables de persistance locale des analyses Prithvi; elle ne doit pas être éditée rétroactivement. Vérification en lecture seule après lancement :

```powershell
docker compose @compose exec api alembic current
```

La base conserve utilisateurs, autorisations, géométries d’analyse, identifiants locaux et états. Les rapports et rasters Prithvi sont enregistrés dans le volume persistant `qatra-prithvi-data`. Une image Docker n’inclut pas les données PostgreSQL ni ces artefacts.

## 8. Lancer Qatra avec les Compose existants

Les quatre fichiers sont complémentaires, mais `docker-compose.local.yml` n’est pas un override portable : il référence le réseau et plusieurs volumes externes nommés `qatra-satellite-week5_*`. Pour une nouvelle machine, commencer avec les fichiers base, GEE et Prithvi. Les ports sont alors frontend `3000`, API `8000`, PostgreSQL `5432` et Redis `6379`; Prithvi est interne sur `8090`.

`docker-compose.local.yml` est exclu du dépôt par le fichier local `.git/info/exclude`; il ne sera donc pas présent dans un clone d’équipe. Son usage décrit ci-dessous concerne seulement une machine où ce fichier et ses ressources existent déjà. `docker-compose.gee.yml` ne contient que la configuration de montage GEE et des variables, sans identifiants; il est ré-inclus explicitement dans Git.

### Première installation / volumes gérés par Compose

```powershell
$env:PRITHVI_ENABLED = "true"
$env:PRITHVI_DEVICE = "cpu"
if (-not (Test-Path ..\model -PathType Container)) { New-Item -ItemType Directory -Path ..\model | Out-Null }
$env:PRITHVI_MODEL_DATA_DIR = (Resolve-Path ..\model).Path
$env:GEE_PROJECT_ID = "<identifiant-projet>"
$env:GEE_EARTHENGINE_CREDENTIALS_DIR = "C:/Users/$env:USERNAME/.config/earthengine"
$compose = @("-f", "docker-compose.yml", "-f", "docker-compose.gee.yml", "-f", "docker-compose.prithvi.yml")
docker volume create qatra-prithvi-data
docker volume create qatra-prithvi-cache
docker compose @compose build api web
docker compose @compose --profile prithvi up -d --no-build
docker compose @compose ps
```

La construction explicite ne vise que les services légers Qatra API/web. L’image `qatra-prithvi-api:latest` importée est réutilisée par `up --no-build`; si elle n’est pas compatible avec le source attendu, la reconstruire séparément (`docker compose @compose build prithvi`) utilise l’image de base importée et ne relance pas la construction de `Dockerfile.model`.

### Environnement satellite local déjà créé

Sur la machine qui possède les volumes et le réseau externes de `docker-compose.local.yml`, la variable est :

```powershell
$env:PRITHVI_ENABLED = "true"
$env:PRITHVI_DEVICE = "cpu"
$env:GEE_PROJECT_ID = "<identifiant-projet>"
$env:GEE_EARTHENGINE_CREDENTIALS_DIR = "C:/Users/$env:USERNAME/.config/earthengine"
$env:PRITHVI_MODEL_DATA_DIR = (Resolve-Path ..\model).Path
$compose = @("-f", "docker-compose.yml", "-f", "docker-compose.local.yml", "-f", "docker-compose.gee.yml", "-f", "docker-compose.prithvi.yml")
docker compose @compose build api web
docker compose @compose --profile prithvi up -d --no-build
docker compose @compose ps
```

Cet override publie API `8001`, frontend `3002`, Prometheus `9091` et Grafana `3003`. Les volumes/réseaux externes doivent déjà exister; ne pas le copier tel quel vers une installation vierge.

Contrôles de disponibilité (Prithvi n’a pas de port hôte) :

```powershell
docker compose @compose ps
docker compose @compose exec api python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8000/api/v1/health').read().decode())"
docker compose @compose exec prithvi python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8090/ready').read().decode())"
docker compose @compose exec prithvi python -c "from app.acquisition import initialize_earth_engine; initialize_earth_engine(); print('Initialisation Earth Engine OK')"

# PDF et autorisation : tests isolés backend, sans job réel.
python -m pytest -q .\backend\tests\test_prithvi_pdf.py .\backend\tests\test_prithvi_public_api.py
```

Si l’override local est actif, l’API interne écoute toujours sur 8000 et l’URL navigateur est `http://localhost:8001`; le frontend est `http://localhost:3002`. Sans override local, ouvrir `http://localhost:3000` et utiliser l’API sur `http://localhost:8000`.

## 9. Parcours utilisateur

Se connecter avec un compte Qatra autorisé (ou suivre la procédure interne de création de compte, sans réutiliser un compte de démonstration privé). Créer/choisir une parcelle agricole, vérifier son contour, choisir une période et lancer une analyse. La suitability agricole peut demander une confirmation ou refuser une zone principalement bâtie/eau.

Les calculs Sentinel-2 et Prithvi sont indépendants. L’interface peut afficher les premiers résultats pendant que Prithvi continue; l’historique permet de rouvrir une analyse ou de reprendre son suivi. Une analyse HLS réelle prend de l’ordre de dizaines de secondes à quelques minutes selon les scènes admissibles, GEE, téléchargement et CPU; ce n’est pas une garantie. Les images rejetées pour couverture/qualité ne sont pas remplacées par des données fabriquées.

L’utilisateur peut examiner les tendances de végétation et d’humidité apparente, les changements inhabituels et leur portée parcelle/contexte, puis ouvrir les détails scientifiques. Le PDF agriculteur est le livrable principal. Le JSON, GeoTIFF, visualisations et éléments XAI restent accessibles via les téléchargements autorisés. Ask Qatra utilise le contexte autorisé de l’analyse sélectionnée. Un signal Prithvi ne prescrit pas l’arrosage; consulter séparément les recommandations Qatra/FAO-56 et effectuer une vérification au champ.

## 10. Jeux de données et reproduction scientifique

Les jeux de données lourds résident dans le répertoire frère `../model`, pas dans Git. Arborescence recommandée :

```text
qatra/
  Qatra/
  model/
  Qatra-Team-Delivery/
```

Chemins validés (relatifs à `model/`) :

- `data_agri_001_dynamic_20261219_173340` — 21 fichiers, 12 711 764 octets.
- `results_agri_001_dynamic_20261219_173750` — 24 fichiers, 7 181 127 octets.
- `data_dynamic_MA001_20261219_171901` — 11 fichiers, 5 613 974 octets.
- `results_dynamic_MA001_20261219_172326` — 24 fichiers, 3 783 711 octets.

Les données contiennent GeoTIFF HLS et métadonnées; les résultats contiennent notamment embeddings historiques, rapports, GeoTIFF et image scientifique. Les quatre répertoires sont nécessaires pour reproduire les deux benchmarks définis ci-dessous. Les autres expériences historiques de `model/` sont facultatives. L’inférence normale requiert GEE, le cache des poids et les volumes applicatifs, pas ces quatre jeux de référence; les données personnelles dans ce répertoire ne doivent pas être copiées sans contrôle.

Avec service Prithvi prêt, répertoire `/model` correctement monté en lecture seule et `/evaluation` monté sur `services/prithvi/evaluation`, exécuter depuis PowerShell :

```powershell
docker compose @compose exec prithvi python -m app.scientific_evaluation `
  --data /model/data_agri_001_dynamic_20261219_173340 `
  --analysis /model/results_agri_001_dynamic_20261219_173750 `
  --output /evaluation/v1/agri001_v1_reproduced `
  --config /app/config/analysis_config.json --seed 20261222
docker compose @compose exec prithvi python -m app.scientific_evaluation `
  --data /model/data_dynamic_MA001_20261219_171901 `
  --analysis /model/results_dynamic_MA001_20261219_172326 `
  --output /evaluation/v1/ma001_v1_reproduced `
  --config /app/config/analysis_config.json --seed 20261222
```

Ces commandes créent des résultats nouveaux dans des dossiers distincts; les répertoires de sortie doivent être absents ou vides. Elles lancent le modèle, ne modifient pas les anciens outputs et peuvent prendre plusieurs minutes sur CPU. Le JSON et les courbes se trouvent sous `services/prithvi/evaluation/v1/<sortie>/`. Résultats versionnés existants : `evaluation/v1/agri001_v1_retry/evaluation.json`, `evaluation_curves.png`, et leurs équivalents `ma001_v1`. Les résultats historiques de modèle comprennent `../model/results_agri_001_dynamic_20261219_173750/advanced_satellite_analysis.png` et `explanation/anomaly_explanation.json`, ainsi que les équivalents dans `results_dynamic_MA001_20261219_172326/`. Les analyses en service publient leur catalogue XAI/rasters dans le volume `qatra-prithvi-data`; utiliser les endpoints Qatra authentifiés plutôt que les chemins internes. Le rapport de recherche et les figures neuf panneaux sont décrits dans [SCIENTIFIC_EVALUATION_REPORT.md](SCIENTIFIC_EVALUATION_REPORT.md). Les XAI d’une analyse réelle sont dans ses artefacts sauvegardés, pas dans les métriques de benchmark.

Séparer les catégories : (1) l’inférence normale acquiert une nouvelle période et ne dépend pas des données sœurs; (2) la reproduction de benchmarks exige les répertoires et outputs réels ci-dessus; (3) les autres outputs historiques sont facultatifs. MA-001 est un cas urbain de démonstration, pas un exemple agricole représentatif. Les comparaisons NDVI/NDMI sont des proxys, les injections synthétiques ne sont pas du terrain validé et les observations répétées ne sont pas indépendantes. Aucun ground truth agricole indépendant n’est disponible.

## 11. Analyse MA-004 existante et démonstration

Importer les deux archives Docker ne restaure pas l’analyse MA-004. Son historique est lié à une ligne PostgreSQL, au volume persistant `qatra-prithvi-data`, à une parcelle/géométrie historique, à des identifiants local et distant, ainsi qu’aux droits de l’utilisateur. Ne pas distribuer de dump de la base de développement ou du volume de données comme exemple public.

Pour une démonstration à une autre équipe, préférer une analyse de test nouvellement autorisée dans leur propre instance, après accord et avec une parcelle de démonstration non personnelle. Si l’architecture ne fournit pas encore un paquet de démonstration assaini qui préserve l’intégrité des références, ne pas exporter l’analyse MA-004 : préparer plutôt un compte et une parcelle fictifs et lancer l’analyse uniquement avec autorisation explicite de l’environnement de démonstration. Aucune nouvelle analyse n’est soumise par ce guide.

## 12. Validation et dépannage

### Commandes reproductibles

```powershell
# Backend (depuis la racine; dépendances de backend installées dans l’environnement Python actif).
python -m pytest -q .\backend\tests

# Frontend (aucun script typecheck dédié dans package.json).
Push-Location .\web
npx tsc --noEmit
Pop-Location

# Prithvi tests (construire seulement cette image test légère si elle n’existe pas).
docker build -f .\services\prithvi\Dockerfile.test -t qatra-prithvi-api-test:latest .\services\prithvi
$service = (Resolve-Path .\services\prithvi).Path
docker run --rm --network none `
  -v "${service}:/app:ro" `
  -v "qatra-prithvi-cache:/root/.cache/huggingface:ro" `
  -e HF_HUB_OFFLINE=1 --entrypoint python qatra-prithvi-api-test:latest `
  -m pytest -q -p no:cacheprovider --basetemp=/tmp/prithvi-pytest /app/tests

# Résultats scientifiques et XAI ciblés (même image/source montée).
docker run --rm --network none `
  -v "${service}:/app:ro" `
  -v "qatra-prithvi-cache:/root/.cache/huggingface:ro" `
  -e HF_HUB_OFFLINE=1 --entrypoint python qatra-prithvi-api-test:latest `
  -m pytest -q -p no:cacheprovider --basetemp=/tmp/prithvi-pytest `
  /app/tests/test_scientific_evaluation.py /app/tests/test_pipeline_contract.py

# Santé API/Prithvi depuis les conteneurs.
docker compose @compose exec api python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8000/api/v1/health').status)"
docker compose @compose exec prithvi python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8090/ready').read().decode())"
```

Ces commandes de test supposent les dépendances Python de backend dans l’environnement actif. L’image de test Prithvi hérite de l’image API; sa construction n’exécute pas `Dockerfile.model` si l’image API/base a été importée. Vérifier GEE dans les logs API/Prithvi après authentification, sans afficher de secrets : `docker compose @compose logs --tail 100 api prithvi`. La disponibilité du PDF et des artefacts se vérifie dans l’interface avec un compte autorisé; ne pas réutiliser un UUID appartenant à une autre personne. Le JSON de benchmark et ses courbes sont sous `services/prithvi/evaluation/v1`.

Derniers résultats communiqués pour cette livraison : backend `748 passed`, une warning déjà connue; vérification TypeScript frontend code retour 0; santé API OK et readiness Prithvi OK. Ils sont repris comme résultats validés antérieurement et ne sont pas réexécutés par la création de ce document. Les données de MA-004 validées donnent 3 zones contextuelles anormales intersectant le contour, 27 autour uniquement et 0 non localisées; ce sont des observations de validation, jamais des constantes applicatives.

| Symptôme | Vérification / action |
|---|---|
| Docker Desktop indisponible | Démarrer Docker Desktop, attendre `docker info`, puis vérifier le moteur Linux. Ne pas lancer un deuxième projet Compose sur les volumes de l’équipe. |
| Poids non trouvés | Contrôler `docker volume inspect qatra-prithvi-cache`, le contenu `hub/models--ibm-nasa-geospatial--Prithvi-EO-2.0-tiny-TL`, puis `HF_HUB_OFFLINE`. Reprendre le cache seulement dans un volume vide; sinon autoriser le téléchargement HF. |
| GEE refusé | Contrôler projet GEE activé/autorisé, chemin `GEE_EARTHENGINE_CREDENTIALS_DIR`, montage en lecture seule et logs sans tokens. Ne jamais remplacer silencieusement une acquisition manquante. |
| Mauvais Compose/ports | Afficher `$compose`, `docker compose @compose ps`, puis utiliser 8000/3000 pour la base ou 8001/3002 avec `docker-compose.local.yml`. Celui-ci exige son réseau et ses volumes externes. |
| Migration différente | Lire `alembic current` et `alembic heads`. Faire examiner les migrations en attente par le responsable avant de toucher une base existante; ne pas modifier 0007 ni supprimer de volume. |
| Dépendances frontend absentes | À la racine `web`, exécuter `npm ci`; vérifier que `node_modules` n’est pas partagé entre branches avec un lockfile différent. |
| Aucune image utilisable | Vérifier dates et seuils de qualité/coverage, disponibilité GEE et période; la couverture du contexte peut rejeter une scène qui couvre le champ. Une réponse partielle/indisponible n’est pas une absence d’anomalie. |

Limites restantes : pas de vérité terrain indépendante; proxys NDVI/NDMI et injections synthétiques ne prouvent pas l’exactitude agricole; patchs contextuels 480 m; dépendance à la qualité, couverture, saison et disponibilité GEE; influence XAI post-hoc non causale; pas de diagnostic de maladie, stress hydrique ou besoin d’irrigation.

