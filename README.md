# HID Waterfall

Un petit oscilloscope visuel pour rapports HID : une fenêtre Python qui montre
en temps réel quels octets d’un périphérique USB changent, sans avoir besoin de
connaître son protocole à l’avance.

Il montre, pour chaque octet :

- un cube avec la valeur actuelle et son taux de changement récent ;
- un waterfall haut → bas où chaque colonne est un octet et chaque ligne un
  instant ; il défile à cadence régulière, même si le périphérique est calme ;
- une couleur chaude pour un changement récent ;
- un masque pour les champs qui changent continuellement (compteur, IMU, etc.).

L’outil lit les rapports sur l’entrée standard. Il est donc indépendant du
matériel de capture : `usbhid-dump`, un fichier rejoué, ou une autre sonde peut
l’alimenter.

## Cas d’usage

- reverse engineering de manettes et claviers HID ;
- capteurs USB, lecteurs RFID de laboratoire, boutons et dongles ;
- repérage immédiat de compteurs, timestamps et IMU ;
- comparaison visuelle d’un état de repos et d’un geste contrôlé.

Le logiciel est **lecture seule** : il ne transmet aucune commande au
périphérique.

## Exemple : DualSense en USB

```bash
sudo usbhid-dump -m 054c:0ce6 -i 3 -e stream -t 0 | python3 hid_waterfall.py
```

La partie privilégiée est seulement `usbhid-dump` ; l’interface graphique reste
lancée avec l’utilisateur courant.

## Autre périphérique HID

Adapte le VID:PID, le numéro d’interface, et la taille fixe du rapport :

```bash
sudo usbhid-dump -m VVVV:PPPP -i N -e stream -t 0 | python3 hid_waterfall.py --bytes 32
```

## Contrôles

- **Pause** : fige l’affichage sans arrêter le flux.
- **Effacer** : vide l’historique de la fenêtre.
- **Masquer bruit** : enlève les octets dont le taux de variation récent dépasse
  le seuil ; pratique pour les compteurs, timestamps et capteurs continus.
- **Clic sur une colonne** : masque manuellement cet octet et grise toute sa
  colonne, sans modifier les autres canaux.

Le programme est un lecteur passif : il ne transmet aucune commande au
périphérique.

## Flux Cynthion live via Packetry (expérimental)

Le bridge Packetry lit un profil JSON et émet les rapports HID reconstitués
depuis la capture Cynthion. **Aucun binaire Packetry n’est fourni par ce
dépôt.** Construis-le ainsi :

```bash
git clone https://github.com/greatscottgadgets/packetry.git packetry-bridge
git -C packetry-bridge checkout 5a7f98b
git -C packetry-bridge apply ../packetry-hid-export.patch
cd packetry-bridge && cargo build && cd ..
```

Puis lance Packetry et ouvre automatiquement une fenêtre par rapport défini
dans le profil :

```bash
./launch-dualsense.sh
```

Le script accepte aussi un profil ciblé, par exemple
`./launch-dualsense.sh dualsense-hid-out.json`.

Dans la fenêtre Packetry qui apparaît, sélectionne **Cynthion** puis démarre la
capture. Le waterfall reçoit alors les rapports du pad décodés depuis le bus
capturé, et non depuis `hidraw`.

### Profils livrés

| Profil | Fenêtre ouverte | Flux |
|---|---|---|
| `dualsense-hid.json` | IN + OUT | observation complète |
| `dualsense-hid-in.json` | DualSense IN (EP4, 64 octets) | boutons, sticks, touchpad, IMU |
| `dualsense-hid-out.json` | DualSense OUT (EP3, 63 octets) | LED, vibration et gâchettes |

Un champ `title` dans `reports[]` devient le titre de la fenêtre. Ajoute une
entrée au JSON pour ouvrir un nouveau waterfall à la taille/direction voulue.

### Schéma du profil JSON

Le même fichier est lu par le bridge Packetry et par `hid_waterfall.py` :

```json
{
  "reports": [
    {
      "endpoint": 4,
      "direction": "in",
      "title": "DualSense IN (EP4, 64 octets)",
      "min_length": 64,
      "max_length": 64
    }
  ]
}
```

| Champ | Requis | Rôle |
|---|---:|---|
| `reports` | oui | liste des flux USB à exporter et visualiser |
| `endpoint` | oui | numéro USB d’endpoint, sans le bit de direction (`4`, pas `0x84`) |
| `direction` | oui | `in` (périphérique → hôte) ou `out` (hôte → périphérique) |
| `min_length` / `max_length` | oui | taille du payload Packetry ; elles doivent être identiques pour un waterfall |
| `title` | non | titre de la fenêtre ; Packetry l’ignore, le launcher l’utilise |

Chaque entrée de `reports[]` ouvre une fenêtre indépendante. Le bridge n’émet
que les transactions correspondant à au moins une entrée : cela évite qu’un
flux rapide (IMU, compteur, etc.) retarde les autres dans le pipe.

### Commandes de lancement

```bash
./launch-dualsense.sh                         # IN + OUT
./launch-dualsense.sh dualsense-hid-in.json   # seulement le pad vers l'hôte
./launch-dualsense.sh dualsense-hid-out.json  # seulement l'hôte vers le pad
```

Le waterfall défile à cadence régulière même sans nouveau paquet. Clique une
colonne pour la griser et l'exclure visuellement.

## DualSense : générer des commandes OUT

Le waterfall est passif. Pour générer des commandes de laboratoire depuis le
PC, [`dualsensectl`](https://github.com/nowrep/dualsensectl) fournit un hôte
HID USB. Depuis son dossier compilé :

```bash
# Lightbar — les offsets 45, 46, 47 du rapport OUT sont R, G, B.
./build/dualsensectl lightbar 255 0 0
./build/dualsensectl lightbar 0 0 255

# Gâchettes adaptatives : vibration ou résistance, puis arrêt.
./build/dualsensectl trigger right vibration 0 8 20
./build/dualsensectl trigger both feedback 0 8
./build/dualsensectl trigger both off

# Atténuation des moteurs/haptiques et des gâchettes : 0 = aucune, 7 = maximale.
./build/dualsensectl attenuation 0 0
```

`dualsensectl` sait régler l'atténuation des haptiques, mais pas lancer un test
direct des moteurs de poignée. Pour cela, utilise `fftest` avec le périphérique
`/dev/input/eventN` associé au DualSense, un jeu ou Steam.

Pour la lightbar, `offset 2` vaut `04` (`valid_flag1`, bit 2) afin d'appliquer
les octets RGB. Pour les gâchettes, `offset 1` active R2 avec `04`, L2 avec
`08`, ou les deux avec `0C`.

## Structure

```text
hid_waterfall.py       fenêtre Tkinter et lecteurs de flux
packetry-hid-export.patch  patch Packetry versionné par ce dépôt
packetry-bridge/       clone local Packetry (ignoré par Git)
```

Le bridge Packetry est actuellement configuré pour le DualSense USB : EP4 IN
(64 octets) et EP3 OUT (63 octets). Le waterfall seul reste générique pour
tout flux HID de taille fixe.

## Clone Packetry associé

Le clone local `packetry-bridge/` est un **dépôt Git indépendant** : il n’est
pas embarqué dans HID Waterfall, mais le patch nécessaire l’est.
`dualsense-hid-in.json` ne sort que EP4 IN (64 octets) ;
`dualsense-hid-out.json` ne sort que EP3 OUT (63 octets). Cela évite de
mettre une direction derrière le flux de l’autre. `dualsense-hid.json` reste
disponible pour exporter les deux. Le pont est activé uniquement avec
`PACKETRY_HID_CONFIG=chemin/vers/profil.json`. Sans cette variable, Packetry
garde son comportement normal. `PACKETRY_HID_JSON=1` reste accepté pour le
profil DualSense intégré, par compatibilité.
