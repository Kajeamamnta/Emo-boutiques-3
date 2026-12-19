# Le Ba Bembe

Site communautaire et API Express pour préserver et partager l'héritage Ba Bembe.

## Démarrage local

1. Installez Node.js 20 ou plus récent.
2. Copiez `.env.example` vers `.env` et définissez un `JWT_SECRET` aléatoire.
3. Lancez `npm install`, puis `npm start`.
4. Ouvrez <http://localhost:3000>.

La première inscription crée un compte membre. Pour initialiser un administrateur lors du premier démarrage, renseignez `ADMIN_EMAIL` et `ADMIN_PASSWORD` avant de lancer le serveur. Le mot de passe n'est jamais fourni par défaut.

## API

- `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me`
- `GET /api/users` (session requise)
- `GET /api/posts` (public)
- `GET /api/health`

Les autres opérations d'administration nécessitent une session administrateur. Les données JSON et téléversements sont stockés localement ; pour un déploiement multi-instance, remplacez ce stockage par une base de données et un stockage de médias adaptés.

## Déploiement

Le service écoute sur `PORT` et sert le frontend depuis `public/`. Configurez `JWT_SECRET` et `APP_ORIGIN` dans les variables secrètes de l'hébergeur. `render.yaml` fournit un point de départ pour Render. Le dépôt source seul ne rend pas le backend accessible en ligne.
