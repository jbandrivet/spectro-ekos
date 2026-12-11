# Spectro Ekos

Module de spectroscopie pour KStars / Ekos, repris de [SpectroBox](https://jbandrivet.github.io/spectrobox/) :
détection de la fente, guidage sur la fente, série de poses du spectre,
extraction, étalonnage en longueur d'onde, enregistrement.

C'est une fenêtre à part. Elle se branche sur le serveur INDI lancé par Ekos :
Ekos et Spectro Ekos voient la même monture et les mêmes caméras.

Site : https://jbandrivet.github.io/spectrobox/ekos.html

> **Attention** : Spectro Ekos a seulement été essayé avec son simulateur,
> pas encore avec un vrai télescope.

## Installer

Il faut un PC sous Linux avec KStars et Ekos, INDI (paquet `indi-bin`) et un
Python 3 récent (essayé avec Python 3.14).

```bash
git clone https://github.com/jbandrivet/spectro-ekos.git
cd spectro-ekos
python3 -m venv venv
venv/bin/pip install -r requirements.txt
venv/bin/python main.py
```

Pour l'avoir dans le menu des applications : `./installer_lanceur.sh`.

## Essayer sans matériel

Onglet Connexion, « Essayer avec le simulateur » : une fausse monture et deux
fausses caméras sur le port 7625 (dossier `simulateur/`). Ekos n'est pas touché.

## Déroulé d'une soirée

1. **Connexion** : démarrer Ekos avec un profil qui contient la monture, la
   caméra de fente et la caméra spectre, puis « Se connecter » (port 7624).
   Choisir les appareils et « Utiliser ces appareils ».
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

- Les images prises par Spectro Ekos arrivent aussi dans Ekos, qui peut
  ouvrir son afficheur FITS à chaque pose. Pour l'éviter : Configuration de
  KStars, page FITS, décocher l'afficheur FITS.
- Ne pas faire tourner le guidage d'Ekos en même temps que celui-ci : un
  message prévient s'il semble actif.
- Réglages gardés dans `~/.config/SpectroEkos/`, journal dans
  `~/.local/share/spectro_ekos/journal.txt`.

## Fichiers

| Fichier | Rôle |
|---|---|
| `main.py` | démarrage |
| `theme95.py` | habillage Windows 95 |
| `app.py` | fenêtre, onglets Connexion et Cible |
| `tab_guidage.py`, `tab_spectre.py` | les deux autres onglets |
| `indi_client.py` | client INDI (images FITS des caméras, monture, impulsions) |
| `vision.py` | étoiles, fente, étoile dans la fente, spectre, étalonnage |
| `guider.py` | étalonnage du guidage, mise sur la fente, guidage |
| `ekos_link.py` | lien avec KStars / Ekos (profils, recherche d'objets, par `gdbus`) |
| `sauvegarde.py` | FITS et .dat |
| `widgets.py` | petits éléments d'affichage |
| `catalogue.json` | objets du catalogue SpectroBox |
| `simulateur/indi_spectro_simu.py` | pilote INDI de simulation |
| `installer_lanceur.sh` | ajoute le lanceur au menu |

## Licence

GNU GPL v3, comme SpectroBox (voir `LICENSE`).
