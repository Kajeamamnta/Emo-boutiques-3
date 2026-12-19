# EMO Sport — application de pronostics football (100 % gratuit, sans carte bancaire)

**Comment ça marche**

1. Chaque matin à 06h00 (Kinshasa), un robot gratuit (GitHub Actions) récupère les matchs du jour, calcule les statistiques, interroge des IA gratuites et publie un fichier de données.
2. L'application affiche ces données : Top 10, tous les matchs, classements, bilan, réglages et mises.
3. L'application s'ouvre aussi sans internet (dernières données enregistrées).

Il n'y a **plus** de WhatsApp ni de serveur payant.

## Ce que l'application affiche

- **Top 10 du jour** et **tous les matchs**, avec pour chacun : pronostic, cote, score probable, probabilités 1/X/2, buts attendus, les 3 scores les plus fréquents, +2,5 buts, les 2 équipes marquent, double chance.
- **Statistiques des équipes** : forme sur 5 matchs (et à domicile / à l'extérieur), buts marqués et encaissés, séries, confrontations directes.
- **Cotes par plateforme** (si la clé The Odds API est fournie), cote juste du modèle et avantage estimé.
- **Avis des IA** (Gemini, Groq) qui se relisent entre elles avant de donner leur avis final.
- **Mise suggérée** selon votre capital (réglable) : Kelly fractionné, plafonné à 2 % par pari et 8 % par jour.
- **Classements** et **bilan réel** : chaque matin, les pronostics de la veille sont comparés aux résultats officiels (1X2, +2,5 buts, les 2 équipes marquent), avec le taux de réussite cumulé, le gain en unités, le score de Brier et un tableau de fiabilité (« 70 % annoncés = combien de réussites ? »).
- **Test sur le passé** (onglet Bilan) : le modèle rejoue les matchs déjà joués de la saison en cours et de la précédente, sans voir l'avenir, et se compare à un modèle naïf.
- Plateformes citées : 1xBet, Premier Bet, Melbet, Betika RDC, Mamabet.

## Installation (une seule fois, environ 30 minutes)

Il vous faut une adresse e-mail et un ordinateur (ou un téléphone en « mode ordinateur » du navigateur). **Aucune carte bancaire.**

### 1. Créez vos clés gratuites

| Service | À quoi ça sert | Obligatoire |
|---|---|---|
| football-data.org (« Register ») | matchs, résultats | **Oui** — le token arrive par e-mail |
| the-odds-api.com | cotes des bookmakers (500 requêtes/mois gratuites) | Non, mais recommandé |
| aistudio.google.com/apikey | IA Gemini | Non |
| console.groq.com | IA Groq | Non |

Sans clé d'IA, l'application fonctionne avec le modèle statistique seul. Avec deux IA, elles se relisent entre elles.

### 2. Mettez le projet sur GitHub

1. Créez un compte gratuit sur github.com.
2. Créez un dépôt **public** nommé par exemple `emo-sport`.
3. Dézippez ce dossier et envoyez-y **tous** les fichiers (« Add file » > « Upload files »), en gardant les dossiers `docs`, `generator` et `.github`.
   Si le dossier caché `.github` n'est pas envoyé, créez les deux fichiers à la main : « Add file » > « Create new file », nom `.github/workflows/daily.yml` puis `.github/workflows/build-apk.yml`, et collez leur contenu.

### 3. Ajoutez vos clés (en secret)

Dépôt > **Settings** > **Secrets and variables** > **Actions** > **New repository secret**. Créez :

- `FOOTBALL_DATA_TOKEN` (obligatoire)
- `ODDS_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY` (facultatifs)

Les clés ne sont jamais visibles dans l'application ni dans le code.

### 4. Activez le site

Dépôt > **Settings** > **Pages** > Source : « Deploy from a branch » > branche `main`, dossier `/docs` > Save.
Votre application sera à l'adresse `https://VOTRE-NOM.github.io/emo-sport/`.

### 5. Lancez le premier calcul

Onglet **Actions** > « Daily EMO Sport » > **Run workflow**. Comptez 3 à 8 minutes (la limite gratuite de Football-Data impose des pauses). Ensuite, le robot tourne tout seul chaque jour à 06h00, et met à jour les scores à 21h00.

### 5 bis. Lancez le test sur le passé (recommandé)

Onglet **Actions** > « Backtest EMO Sport » > **Run workflow** (2 à 5 minutes). Il se relance ensuite chaque lundi. Le résultat apparaît dans l'application, onglet **Bilan**. Si le Brier du modèle est inférieur à celui du modèle naïf, il apporte une vraie information ; sinon, ne misez pas.

### 6. Installez l'application sur votre téléphone

**Option A — immédiate** : ouvrez l'adresse du site dans Chrome > menu ⋮ > **« Installer l'application »** (ou « Ajouter à l'écran d'accueil »). Elle apparaît comme une vraie application et s'ouvre sans internet.

**Option B — fichier APK** : onglet **Actions** > « Build APK » > **Run workflow**. Au bout de 5 à 10 minutes, ouvrez l'exécution terminée et téléchargez **EMO-Sport-apk** (en bas de page, dans « Artifacts »). Dézippez, envoyez `app-debug.apk` sur le téléphone et installez-le (autorisez « sources inconnues » ; l'avertissement de sécurité est normal pour un APK qui ne vient pas du Play Store). Cet APK se met à jour tout seul : il lit les données en ligne, il n'a pas besoin d'être reconstruit chaque jour.

Si « Build APK » échoue, utilisez l'Option A, ou le site gratuit pwabuilder.com : saisissez l'adresse de votre site et choisissez « Android ».

## Réglages et limites à connaître

- **Couverture des matchs** : la version gratuite de Football-Data couvre 12 compétitions (Premier League, Liga, Serie A, Bundesliga, Ligue 1, Ligue des Champions, Championship, Eredivisie, Liga Portugal, Brasileirão, Euro, Coupe du Monde). Les championnats africains (Linafoot, CAF) ne sont pas inclus : il faudrait une autre source de données.
- **Modèle** : loi de Poisson (force d'attaque et de défense pondérée par la forme récente, avantage du terrain), fusionnée à 35 % avec les probabilités du marché. Les blessures, suspensions et compositions ne sont **pas** prises en compte.
- **Cotes** : elles viennent de bookmakers internationaux et peuvent différer de celles de votre plateforme. Vérifiez toujours la cote réelle avant de parier.
- **Calendrier** : GitHub peut suspendre les tâches planifiées d'un dépôt resté inactif 60 jours. Si le robot s'arrête, ouvrez l'onglet Actions et cliquez sur « Enable ».
- **Test sur le passé** : il n'inclut pas les cotes (l'historique des cotes n'est pas gratuit) : il mesure la qualité des pronostics, pas le gain d'argent. Le gain réel se mesure à partir de demain avec le bilan quotidien.
- **Mode démo** : tant que le robot n'a pas tourné, l'application affiche des données fictives (bandeau jaune).
- Les noms de modèles IA (`GEMINI_MODEL`, `GROQ_MODEL`) peuvent changer chez les fournisseurs : vous pouvez les ajouter comme variables dans le fichier `daily.yml` si besoin.

## Jeu responsable

Les paris comportent un risque de perte et aucun pronostic ne garantit un gain : les cotes intègrent déjà l'essentiel des statistiques. 18 ans minimum. Ne misez que ce que vous pouvez perdre, fixez-vous une limite et arrêtez si le jeu devient un problème. Suivez le bilan de l'application pendant au moins un mois avant de miser de l'argent réel.
