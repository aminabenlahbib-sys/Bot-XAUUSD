# Bot de signaux XAUUSD : guide d'utilisation

Le bot lit les bougies de l'or dans ton MetaTrader 5, analyse le 4h, le 1h, le 15m et le 5m (ICT / SMC / price action / Fibonacci), et t'affiche les setups avec entrée, stop-loss et objectifs.
**Il ne passe aucun ordre** : c'est toi qui décides et qui places le trade dans MT5. Ce n'est pas un conseil financier.

Le lien avec MetaTrader 5 ne marche que **sur un PC Windows** où MT5 est installé.

---

## Étape 1 : installer Python (une seule fois)
1. Va sur https://www.python.org/downloads/ et télécharge Python 3.12 (ou plus récent).
2. Lance l'installateur et **coche « Add python.exe to PATH »** en bas de la première fenêtre, puis « Install Now ».

## Étape 2 : préparer le dossier du bot (une seule fois)
1. Crée un dossier, par exemple `C:\BotXAU`, et mets-y les fichiers `bot_xauusd_smc.py` et `requirements.txt`.
2. Ouvre ce dossier dans l'Explorateur, clique dans la barre d'adresse, tape `powershell` et appuie sur Entrée. Une fenêtre bleue s'ouvre, déjà dans le bon dossier.
3. Tape cette commande puis Entrée :
   ```
   pip install -r requirements.txt
   ```
   Elle installe les outils nécessaires, dont le module officiel `MetaTrader5`.

## Étape 3 : préparer MetaTrader 5
1. Ouvre MT5 et connecte-toi à ton compte (démo ou réel, le bot lit seulement les prix).
2. Dans la fenêtre « Observation du marché », vérifie le nom exact de l'or chez ton courtier : `XAUUSD`, `XAUUSDm`, `GOLD`… Si ce n'est pas `XAUUSD`, tu l'ajouteras avec `--symbole`.
3. Laisse MT5 **ouvert** pendant que le bot tourne.

## Étape 4 : lancer le bot
Dans la fenêtre PowerShell :
```
python bot_xauusd_smc.py
```
Si ton courtier nomme l'or autrement :
```
python bot_xauusd_smc.py --symbole XAUUSDm
```

## Étape 5 : lire le résultat
Le bot affiche, dans l'ordre :
- **Biais** 4h, 1h et 15m (HAUSSIER / BAISSIER) et le dernier BOS ou CHoCH.
- **Range 1h** : le prix est-il en PREMIUM (cher, on cherche plutôt des ventes) ou en DISCOUNT (bon marché, on cherche plutôt des achats), avec les niveaux de Fibonacci 50 / 61,8 / 70,5 / 79 %.
- **Liquidité** : PDH / PDL (plus haut et plus bas d'hier), range asiatique, sommets et creux 1h pas encore pris.
- **Zones** : order blocks (OB) et fair value gaps (FVG) en 1h et 15m les plus proches du prix.
- **Signal** : s'il y en a un, par exemple :
  ```
  XAUUSD ACHAT (long) | 05/12 14:35 | confiance 80/100
    Entrée 2651.20 | SL 2644.10 (7.10 $)
    TP1 2668.40 (liquidité, R/R 1:2.4) | TP2 2675.00
    Confluences : sweep du PDL puis CHoCH 5m, biais 4h et 1h alignés, kill zone New York AM, ...
  ```
  Tu reportes ensuite toi-même l'entrée, le SL et le TP dans MT5, après avoir vérifié sur ton graphique.
  Plus la note de confiance est haute, plus il y a de confluences (ce n'est pas une probabilité de gain).

Si rien ne s'affiche dans « Signal », c'est normal : le bot attend qu'un setup complet se forme. Il est volontairement sélectif.

## Les autres commandes
| Commande | Ce qu'elle fait |
|---|---|
| `python bot_xauusd_smc.py --surveiller` | Reste ouvert et vérifie chaque minute. Affiche chaque nouveau signal (et l'envoie sur Telegram si configuré). Ferme avec Ctrl+C. |
| `python bot_xauusd_smc.py --backtest` | Rejoue la stratégie sur l'historique et affiche le taux de réussite et le total en R (1R = le risque d'un trade). |
| `--sans-kill-zone` | Accepte aussi les setups en dehors des kill zones. |
| `--biais-souple` | Le biais 1h suffit si le 4h n'est pas contraire. |
| `--jours 90` | Charge plus d'historique (par défaut 45 jours). |
| `--decalage-serveur 2` | Force le fuseau du serveur MT5 (UTC+2 ici) si les heures affichées sont fausses. |

## Alertes Telegram sur ton téléphone (facultatif)
1. Dans Telegram, écris à **@BotFather**, envoie `/newbot` et suis les étapes : il te donne un **token**.
2. Envoie un message à ton nouveau bot, puis ouvre `https://api.telegram.org/bot<TON_TOKEN>/getUpdates` dans ton navigateur et note le nombre après `"chat":{"id":`.
3. Avant de lancer le bot, dans PowerShell :
   ```
   $env:TELEGRAM_TOKEN="ton_token"
   $env:TELEGRAM_CHAT_ID="ton_chat_id"
   python bot_xauusd_smc.py --surveiller
   ```

## Faire tourner le bot en ligne, sans PC (GitHub Actions)
Le bot peut tourner gratuitement sur GitHub, toutes les 5 minutes du lundi au vendredi (6h-20h UTC), et t'envoyer chaque nouveau signal sur Telegram. Tout se règle depuis le téléphone.
- Fichiers à mettre dans un dépôt GitHub **public** (gratuit et illimité) : `bot_xauusd_smc.py`, `requirements.txt` et `.github/workflows/bot_xauusd.yml`.
- Dans le dépôt : Settings > Secrets and variables > Actions > New repository secret, crée `TELEGRAM_TOKEN` et `TELEGRAM_CHAT_ID`. Ils restent cachés même si le dépôt est public.
- Onglet Actions > Bot XAUUSD > Run workflow : tu dois recevoir un message de test sur Telegram.
- Il utilise la source `yahoo` (future GC=F, quelques $ d'écart avec le spot) et le mode `--une-fois`, qui retient les signaux déjà envoyés dans `signaux_envoyes.json`.
- **Pré-alerte** : dès qu'un sweep de liquidité est fait dans le sens du biais, le bot envoie une pré-alerte avec le niveau de CHoCH à surveiller et un plan (ordre Buy Stop / Sell Stop, SL, TP). Toutes les pré-alertes ne seront pas confirmées.
- **News** : chaque matin, le bot envoie les annonces USD à fort impact du jour (calendrier ForexFactory) avec l'effet habituel sur l'or, et ajoute un avertissement aux signaux proches d'une annonce.
- Les lancements planifiés de GitHub peuvent avoir quelques minutes de retard : vérifie toujours le prix sur ton graphique avant d'entrer.
- Si le dépôt ne bouge pas pendant 60 jours, GitHub met la planification en pause : onglet Actions > Bot XAUUSD > Enable workflow pour la relancer.

## Problèmes fréquents
- **« Connexion à MetaTrader 5 impossible »** : MT5 n'est pas ouvert, ou pas connecté au compte. Si tu as plusieurs MT5 installés, ouvre celui de ton courtier avant de lancer le bot.
- **« Symbole XAUUSD introuvable »** : le bot affiche les noms disponibles chez ton courtier, relance avec `--symbole` et le bon nom.
- **« python n'est pas reconnu »** : Python a été installé sans cocher « Add to PATH ». Réinstalle-le en cochant la case.
- **Les heures semblent décalées** : utilise `--decalage-serveur` (souvent 2 en hiver, 3 en été).

## Autres sources de données (sans MT5)
- `--source yahoo` : sans compte, mais c'est le future GC=F (quelques $ d'écart avec le spot).
- `--source twelvedata` : prix spot XAU/USD, avec une clé gratuite de twelvedata.com dans `TWELVEDATA_KEY` (en ligne : secret GitHub `TWELVEDATA_KEY`).
- `--source oanda` : même flux que GoCharting, avec un jeton API d'un compte démo OANDA dans `OANDA_TOKEN`.
- `--source csv --csv fichier.csv` : un export de bougies 1m ou 5m (colonnes time,open,high,low,close).

## La méthode en résumé
| Unité | Rôle |
|---|---|
| 4h | Biais : structure de marché (BOS / CHoCH) |
| 1h | Confirmation, premium/discount, Fibonacci OTE 62-79 %, OB et FVG, liquidité |
| 15m | OB / FVG plus fins, creux et sommets de liquidité |
| 5m | Déclencheur : sweep de liquidité puis CHoCH, en kill zone |

Kill zones (heure de New York) : Londres 2h-5h, NY AM 7h-10h, NY PM 13h-15h. SL sous la mèche du sweep, avec une marge (0,3 ATR 5m, au moins 0,8 $) et au moins 1 ATR 15m de l'entrée. TP1 = première liquidité à au moins 2R (plafonné à 3R), TP2 = la liquidité suivante.

## Gestion des trades
- **Break-even** : chaque signal indique un prix (à +1R). Quand il est atteint, remonte ton SL au prix d'entrée.
- **Un seul trade par setup** : après un signal, le bot n'en envoie pas d'autre dans le même sens pendant 3 h.
- **News** : en ligne, aucun signal n'est envoyé 30 min avant ou après une news USD à fort impact.
- **Pré-alertes** : ce ne sont pas des trades. N'utilise pas d'ordre Buy Stop / Sell Stop, attends le signal confirmé.
- Pour comparer anciens et nouveaux réglages sur l'historique : onglet Actions > Analyse durées > Run workflow. Réglages modifiables en haut du fichier, dans `CONFIG`.
