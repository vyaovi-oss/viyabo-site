# VIYABO – viyabo.me

Portfolio de Victor Yaovi Boimah (VIYABO), avec un panel admin.

## Pages
- `/` Accueil
- `/a-propos` À propos (bio, parcours, services)
- `/realisations` Projets + galerie
- `/contact` Contact
- `/admin` Panel admin (logos clients, projets, galerie)

## Render
- Build command : `pip install -r requirements.txt`
- Start command : `gunicorn app:app`

## Variables d'environnement (Render → Environment)
| Nom | Valeur |
|---|---|
| `DATABASE_URL` | lien de connexion Neon (postgresql://...) |
| `ADMIN_PASSWORD` | ton mot de passe du panel admin |
| `SECRET_KEY` | une longue suite de caractères au hasard |
| `CLOUDINARY_CLOUD_NAME` | `kp0xx3bk` |
| `CLOUDINARY_API_KEY` | ta clé API Cloudinary |
| `CLOUDINARY_API_SECRET` | ton secret API Cloudinary |

Les tables de la base sont créées toutes seules au premier démarrage, avec les projets et clients de départ.
