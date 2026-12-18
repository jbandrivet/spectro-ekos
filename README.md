# Spectro Ekos

Module de spectroscopie pour KStars / Ekos, repris de [SpectroBox](https://jbandrivet.github.io/spectrobox/) :
détection de la fente, guidage sur la fente, série de poses du spectre,
extraction, étalonnage en longueur d'onde, enregistrement.

C'est une fenêtre à part. Elle se branche sur le serveur INDI lancé par Ekos :
Ekos et Spectro Ekos voient la même monture et les mêmes caméras.

À l'ouverture, Spectro Ekos fait tout seul :

1. si KStars manque, il le télécharge et l'installe avec Ekos et les pilotes
   INDI (le mot de passe est demandé une fois) ;
2. il lance KStars **caché**, en arrière-plan, sans fenêtre ;
3. il démarre Ekos avec le dernier profil utilisé ;
4. il se connecte au serveur INDI d'Ekos et reprend les appareils choisis.

Boutons et champs sont gros (44 px de haut, texte 15 px), comme l'écran
tactile de SpectroBox : utilisables au doigt ou avec des gants.

Site : https://jbandrivet.github.io/spectrobox/ekos.html

> **Attention** : Spectro Ekos a seulement été essayé avec son simulateur,
> pas encore avec un vrai télescope.

## Installer

Sur Ubuntu 24.04 ou plus récent, Debian 13 ou plus récent : télécharger
**[spectro-ekos_all.deb](https://github.com/jbandrivet/spectro-ekos/releases/latest/download/spectro-ekos_all.deb)**,
puis, dans le dossier du téléchargement :

```bash
sudo apt install ./spectro-ekos_all.deb
```

Spectro Ekos est alors dans le menu des applications.

### Sans le .deb

Il faut un PC sous Linux et un Python 3 récent (essayé avec Python 3.14).
KStars, Ekos et INDI sont installés par Spectro Ekos s'ils manquent :
dépôt INDI (`ppa:mutlaqja/ppa`) sur Ubuntu, sinon paquets de la distribution
(apt, dnf, pacman), sinon Flatpak.

```bash
git clone https://github.com/jbandrivet/spectro-ekos.git
cd spectro-ekos
python3 -m venv venv
venv/bin/pip install -r requirements.txt
venv/bin/python main.py
```

Pour l'avoir dans le menu des applications : `./installer_lanceur.sh`.

## Mise à jour

Spectro Ekos regarde tout seul, au démarrage, s'il existe une version plus récente sur GitHub.
Si oui, le bouton **Mise à jour** (en haut à droite) devient vert : un clic montre les nouveautés
et installe. Avec le .deb, le mot de passe est demandé ; dossier cloné avec git : `git pull` ;
dossier copié : l'ancienne version est gardée dans `.version_precedente/`. Les réglages ne sont
pas touchés. La version 1.0.0 n'a pas ce bouton : refaire une fois l'installation du .deb.

## Essayer sans matériel

Onglet Connexion, « Essayer avec le simulateur » : une fausse monture et deux
fausses caméras sur le port 7625 (dossier `simulateur/`). Ekos n'est pas touché.

## Déroulé d'une soirée

1. **Connexion** : rien à faire d'habitude, KStars et Ekos démarrent seuls.
   La première fois : choisir le profil Ekos qui contient la monture, la
   caméra de fente et la caméra spectre, puis DÉMARRER EKOS. Pour créer ce
   profil : MONTRER KSTARS (KStars redémarre à l'écran), puis Ekos.
   Choisir les appareils et UTILISER CES APPAREILS (gardés pour la suite).
2. **Cible** : taper le nom (Véga, M 57…), « Chercher dans KStars », puis
   « Envoyer le GoTo ». Jamais de Sync.
3. **Fente et guidage** :
   - « Une pose », puis « Détecter la fente » (mors éclairés) ou la placer à
     la main (2 clics). La fente est gardée d'une fois sur l'autre.
   - « Étalonner » (une fois par soirée si la caméra ne tourne pas). Il prend
     une étoile seule, loin de la fente, et part dans le sens qui s'en éloigne.
   - Cliquer sur l'étoile visée, « Mettre l'étoile sur la fente », puis « Guider ».
4. **Spectre** : pose, nombre, « Lancer la série ». Chaque pose attend que
   l'étoile soit tenue sur la fente. Les images vont dans
   `~/Images/Spectro_Ekos/AAAA-MM-JJ/` (la date change à midi), avec l'image
   empilée.
5. **Étalonnage en longueur d'onde** : « Ajouter une raie », cliquer sur un
   creux ou un pic, choisir la raie (Balmer, néon…). 2 raies minimum,
   « Calculer ». « Enregistrer le spectre » écrit un .dat et un .fits 1D.

## Mesure de l'étoile dans la fente

La lumière qui entre dans la fente disparaît de la caméra de fente. Le
programme mesure l'étoile sur ce qui déborde de chaque côté : ajustement de
l'étoile sur les pixels visibles, puis comparaison gauche / droite quand elle
est à cheval. Si l'étoile disparaît entièrement dans la fente, il ne corrige
pas et attend.

## À savoir

- KStars caché : lancé par Spectro Ekos sans fenêtre, il est fermé à la
  fermeture de Spectro Ekos. Un KStars ouvert à la main, ou montré par
  MONTRER KSTARS, reste ouvert. La case « KStars et Ekos cachés » et la case
  « Démarrer tout seuls » se décochent dans l'onglet Connexion.
- Au tout premier lancement de KStars, il s'ouvre à l'écran pour ses
  questions (lieu d'observation…), même si la case « cachés » est cochée.
- Les images prises par Spectro Ekos arrivent aussi dans Ekos. Quand KStars
  est à l'écran, il peut ouvrir son afficheur FITS à chaque pose ; caché, il
  n'ouvre rien.
- Journal de KStars caché : `~/.local/share/spectro_ekos/kstars.log`.
- Ne pas faire tourner le guidage d'Ekos en même temps que celui-ci : un
  message prévient s'il semble actif.
- Réglages gardés dans `~/.config/SpectroEkos/`, journal dans
  `~/.local/share/spectro_ekos/journal.txt`.

## Fichiers

| Fichier | Rôle |
|---|---|
| `main.py` | démarrage |
| `theme95.py` | habillage Windows 95 à gros boutons |
| `app.py` | fenêtre, onglets Connexion et Cible |
| `tab_guidage.py`, `tab_spectre.py` | les deux autres onglets |
| `indi_client.py` | client INDI (images FITS des caméras, monture, impulsions) |
| `vision.py` | étoiles, fente, étoile dans la fente, spectre, étalonnage |
| `guider.py` | étalonnage du guidage, mise sur la fente, guidage |
| `ekos_link.py` | lien avec KStars / Ekos : installation, lancement caché, profils, recherche d'objets (par `gdbus`) |
| `mise_a_jour.py`, `maj_bouton.py` | mise à jour depuis les versions publiées sur GitHub |
| `sauvegarde.py` | FITS et .dat |
| `widgets.py` | petits éléments d'affichage |
| `catalogue.json` | objets du catalogue SpectroBox |
| `simulateur/indi_spectro_simu.py` | pilote INDI de simulation |
| `installer_lanceur.sh` | ajoute le lanceur au menu (sans le .deb) |
| `paquet/` | fabrication du .deb (programme en Rust) |

## Publier une version

Changer `VERSION`, envoyer sur GitHub, puis fabriquer le .deb et le joindre à la version
(sans lui, la mise à jour ne marche pas chez ceux qui ont installé le .deb) :

```bash
mkdir -p dist && rustc -O paquet/faire_deb.rs -o dist/faire_deb && dist/faire_deb
gh release create vX.Y.Z dist/*.deb --title "Spectro Ekos X.Y.Z" --notes "ce qui change"
```

## Licence

GNU GPL v3, comme SpectroBox (voir `LICENSE`).
