#!/usr/bin/env python3
"""
Bot de signaux XAUUSD multi-unités de temps (ICT / SMC / price action / Fibonacci)
=================================================================================
Outil d'AIDE À LA DÉCISION : il ne passe aucun ordre. Ce n'est pas un conseil financier.

Logique (top-down) :
  4h  : biais directionnel par la structure de marché (BOS / CHoCH)
  1h  : confirmation du biais, dealing range, premium / discount, Fibonacci (OTE 62-79 %),
        order blocks et FVG non invalidés, liquidité (sommets / creux non pris, sommets égaux)
  15m : order blocks / FVG plus fins, creux / sommets de liquidité
  5m  : déclencheur = prise de liquidité (sweep) puis CHoCH dans le sens du biais,
        de préférence pendant une kill zone (Londres, New York)

Signal ACHAT (l'inverse pour VENTE) :
  1. Biais 4h et 1h haussier
  2. Sweep d'un creux (PDL, bas de session asiatique, creux 15m ou 5m) : mèche sous le niveau,
     clôture au-dessus
  3. Le sweep se fait en discount (sous 50 % du range 1h) OU dans un OB / FVG haussier 1h ou 15m
  4. CHoCH 5m : clôture au-dessus du dernier sommet 5m confirmé
  5. Entrée à la clôture de la bougie de CHoCH, SL sous la mèche du sweep,
     TP1 = première liquidité au-dessus offrant au moins le R/R minimum, TP2 = la suivante

Sources de données :
  --source mt5    : (par défaut) lit les bougies dans ton terminal MetaTrader 5 ouvert (Windows,
                    pip install MetaTrader5). Lecture seule, aucun ordre envoyé.
  --source oanda  : même flux que ton graphique GoCharting (OANDA). Compte démo gratuit,
                    jeton API dans la variable d'environnement OANDA_TOKEN.
  --source twelvedata : prix spot XAU/USD, clé gratuite twelvedata.com dans TWELVEDATA_KEY.
  --source yahoo  : sans compte, mais c'est le future GC=F (écart de quelques $ avec le spot).
  --source csv    : fichier exporté (MT4/MT5, etc.) en 1m ou 5m : time,open,high,low,close

Exemples :
  python bot_xauusd_smc.py                         # analyse actuelle (MetaTrader 5)
  python bot_xauusd_smc.py --symbole XAUUSDm       # si ton courtier nomme l'or autrement
  python bot_xauusd_smc.py --source yahoo --backtest
  python bot_xauusd_smc.py --surveiller            # alerte à chaque nouveau signal (+ Telegram)
  python bot_xauusd_smc.py --source yahoo --une-fois   # en ligne (GitHub Actions) : une vérification,
                                                       # envoie les nouveaux signaux sur Telegram puis s'arrête
"""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

# ----------------------------------------------------------------------------
# Réglages
# ----------------------------------------------------------------------------
CONFIG = {
    "fuseau_affichage": "Africa/Casablanca",
    "swing": {"4h": 3, "1h": 3, "15m": 3, "5m": 2},   # bougies de chaque côté pour un pivot
    "biais_strict": True,       # True : 4h ET 1h alignés ; False : le 1h suffit si le 4h n'est pas contre
    "kill_zones_obligatoires": True,
    "kill_zones_ny": [(2, 5, "Londres"), (7, 10, "New York AM"), (13, 15, "New York PM")],  # heures New York
    "rr_min": 2.0,              # R/R minimum pour TP1
    "rr_max": 3.0,              # TP1 plafonné (la liquidité plus lointaine devient TP2). Avant : 5
    "sweep_validite": 36,       # bougies 5m pendant lesquelles un sweep reste exploitable (3 h)
    "sl_marge_atr": 0.3,        # marge sous/sur la mèche du sweep, en ATR 5m. Avant : 0.1
    "sl_marge_dollars": 0.8,    # marge minimale en $ (spread + écart entre le flux du bot et celui du courtier)
    "sl_min_atr_15m": 1.0,      # SL au moins à 1 ATR 15m de l'entrée (sinon le bruit normal le touche). 0 = désactivé
    "be_a_r": 1.0,              # à +1R, remonter le SL au prix d'entrée (break-even). 0 = désactivé
    "pause_meme_sens_h": 3,     # pas de nouveau signal dans le même sens pendant 3 h (évite 3 trades sur le même setup)
    "bloquer_news_min": 30,     # en ligne : pas de signal 30 min avant / après une news USD à fort impact. 0 = simple avertissement
    "risque_max_atr_1h": 1.5,   # on ignore les setups dont le SL est trop large
    "fvg_min_atr": 0.15,        # taille minimale d'un FVG, en ATR
    "zones_max": 8,             # OB/FVG gardés par côté et par unité de temps
    "egalite_tolerance_atr": 0.15,  # sommets/creux « égaux » (liquidité)
    "jours_historique": 45,
    "score_min_alerte": 85,     # en ligne : on n'envoie que les signaux / pré-alertes avec au moins ce score
}

RESAMPLE = {"15m": "15min", "1h": "1h", "4h": "4h"}
DUREES = {"5m": pd.Timedelta("5min"), "15m": pd.Timedelta("15min"),
          "1h": pd.Timedelta("1h"), "4h": pd.Timedelta("4h")}

# ----------------------------------------------------------------------------
# Données (base 5 minutes, les autres unités sont reconstruites à partir d'elle)
# ----------------------------------------------------------------------------
def charger_oanda(jours, instrument="XAU_USD"):
    import requests
    token = os.environ.get("OANDA_TOKEN")
    if not token:
        sys.exit("Variable OANDA_TOKEN manquante (voir LISEZMOI). Ou utilise --source yahoo.")
    hote = "https://api-fxtrade.oanda.com" if os.environ.get("OANDA_ENV") == "live" else "https://api-fxpractice.oanda.com"
    url = f"{hote}/v3/instruments/{instrument}/candles"
    debut = datetime.now(timezone.utc) - timedelta(days=jours)
    lignes = []
    while True:
        r = requests.get(url, headers={"Authorization": f"Bearer {token}"},
                         params={"granularity": "M5", "price": "M", "count": 5000,
                                 "from": debut.strftime("%Y-%m-%dT%H:%M:%SZ")}, timeout=20)
        r.raise_for_status()
        bougies = r.json().get("candles", [])
        for b in bougies:
            if b["complete"]:
                m = b["mid"]
                lignes.append((b["time"], float(m["o"]), float(m["h"]), float(m["l"]), float(m["c"])))
        if len(bougies) < 5000:
            break
        debut = pd.Timestamp(bougies[-1]["time"]).to_pydatetime() + timedelta(seconds=1)
    df = pd.DataFrame(lignes, columns=["time", "open", "high", "low", "close"])
    df["time"] = pd.to_datetime(df["time"], utc=True, format="ISO8601")
    return df.drop_duplicates("time").set_index("time").sort_index()


def charger_mt5(jours, symbole="XAUUSD", decalage_h=None):
    """Lit les bougies 5m directement dans ton terminal MetaTrader 5 (Windows, MT5 ouvert et connecté).
    Lecture seule : aucun ordre n'est envoyé."""
    try:
        import MetaTrader5 as mt5
    except ImportError:
        sys.exit("Package manquant : pip install MetaTrader5  (fonctionne uniquement sous Windows)")
    if not mt5.initialize():
        sys.exit(f"Connexion à MetaTrader 5 impossible ({mt5.last_error()}). Ouvre MT5 et connecte-toi à ton compte.")
    try:
        if mt5.symbol_info(symbole) is None:
            proches = [x.name for x in (mt5.symbols_get() or []) if "XAU" in x.name.upper() or "GOLD" in x.name.upper()]
            sys.exit(f"Symbole {symbole} introuvable chez ton courtier. Essaie --symbole avec : {', '.join(proches) or '?'}")
        mt5.symbol_select(symbole, True)
        rates = mt5.copy_rates_from_pos(symbole, mt5.TIMEFRAME_M5, 0, min(jours * 288, 99000))
        if rates is None or len(rates) == 0:
            sys.exit(f"Aucune bougie reçue de MT5 ({mt5.last_error()}).")
        # MT5 donne l'heure du serveur du courtier : on estime le décalage avec l'heure UTC réelle
        # (marché fermé le week-end : dernier tick ancien -> on prend UTC+2, le plus courant, ou --decalage-serveur)
        if decalage_h is None:
            tick = mt5.symbol_info_tick(symbole)
            ecart = (tick.time - time.time()) / 3600 if tick else 99
            decalage_h = round(ecart) if -12 <= ecart <= 14 else 2
    finally:
        mt5.shutdown()
    df = pd.DataFrame(rates)
    df["time"] = pd.to_datetime(df["time"] - decalage_h * 3600, unit="s", utc=True)
    df = df.set_index("time")[["open", "high", "low", "close"]].astype(float)
    print(f"MT5 : {len(df)} bougies 5m de {symbole} (décalage serveur estimé : UTC{decalage_h:+d})")
    return df


def charger_twelvedata(jours, symbole="XAU/USD", taille=5000, max_requetes=3):
    """Prix spot XAU/USD de Twelve Data (clé gratuite dans TWELVEDATA_KEY, 800 requêtes/jour)."""
    import requests
    cle = os.environ.get("TWELVEDATA_KEY")
    if not cle:
        sys.exit("Variable TWELVEDATA_KEY manquante. Ou utilise --source yahoo.")
    debut = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=jours)
    lignes, fin = [], None
    for _ in range(max_requetes):   # 5000 bougies au plus par requête
        params = {"symbol": symbole, "interval": "5min", "outputsize": taille, "timezone": "UTC",
                  "order": "desc", "apikey": cle.strip()}
        if fin is not None:
            params["end_date"] = (fin - pd.Timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")
        r = requests.get("https://api.twelvedata.com/time_series", params=params, timeout=30)
        donnees = r.json()
        if donnees.get("status") != "ok":
            if lignes:
                break
            sys.exit(f"Twelve Data : {donnees.get('message', 'réponse invalide')}")
        valeurs = donnees.get("values", [])
        for v in valeurs:
            lignes.append((v["datetime"], float(v["open"]), float(v["high"]), float(v["low"]), float(v["close"])))
        if not valeurs:
            break
        fin = pd.Timestamp(valeurs[-1]["datetime"], tz="UTC")
        if fin <= debut or len(valeurs) < taille:
            break
    df = pd.DataFrame(lignes, columns=["time", "open", "high", "low", "close"])
    df["time"] = pd.to_datetime(df["time"], utc=True)
    df = df.drop_duplicates("time").set_index("time").sort_index()
    # Twelve Data renvoie aussi des bougies pendant la fermeture du week-end : on les retire
    # (marché de l'or fermé du vendredi 22h au dimanche 22h UTC environ)
    j, h = df.index.dayofweek, df.index.hour
    ferme = (j == 5) | ((j == 6) & (h < 22)) | ((j == 4) & (h >= 22))
    if taille == 5000:
        print(f"Twelve Data : {len(df)} bougies 5m, {int(ferme.sum())} bougies de week-end retirées", file=sys.stderr)
    df = df[~ferme]
    return df[df.index >= debut]


def charger_yahoo(jours, symbole="GC=F"):
    import yfinance as yf
    df = yf.download(symbole, interval="5m", period=f"{min(jours, 59)}d", progress=False, auto_adjust=False)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df.rename(columns=str.lower)[["open", "high", "low", "close"]].dropna()
    df.index = pd.to_datetime(df.index, utc=True)
    df.index.name = "time"
    return df


def charger_csv(chemin):
    df = pd.read_csv(chemin)
    df.columns = [c.strip().lower() for c in df.columns]
    df["time"] = pd.to_datetime(df["time"], utc=True)
    df = df.set_index("time").sort_index()[["open", "high", "low", "close"]].astype(float)
    return df.resample("5min").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()


def garder_bougies_cloturees(df):
    maintenant = pd.Timestamp.now(tz="UTC")
    return df[df.index + DUREES["5m"] <= maintenant]


def reechantillonner(df5, regle):
    return df5.resample(regle).agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()

# ----------------------------------------------------------------------------
# Structure de marché, zones (OB / FVG) et liquidité, sans regarder le futur
# ----------------------------------------------------------------------------
def atr(df, n=14):
    c = df["close"]
    tr = pd.concat([df["high"] - df["low"], (df["high"] - c.shift()).abs(),
                    (df["low"] - c.shift()).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def analyser_structure(df, w, avec_zones=True, cfg=CONFIG):
    """Parcourt les bougies une par une. Chaque ligne ne contient que ce qui était
    connu à la clôture de cette bougie."""
    n = len(df)
    o, h, l, c = (df[k].to_numpy() for k in ("open", "high", "low", "close"))
    a = atr(df).to_numpy()
    t = df.index
    sh, sl = np.full(n, np.nan), np.full(n, np.nan)
    rh, rl = np.full(n, np.nan), np.full(n, np.nan)
    tendance = np.zeros(n, dtype=int)
    evenement = np.array([""] * n, dtype=object)
    zones_h, zones_b = np.empty(n, dtype=object), np.empty(n, dtype=object)
    liq_h, liq_b = np.empty(n, dtype=object), np.empty(n, dtype=object)

    dern_sh = dern_sl = np.nan
    i_sh = i_sl = 0
    sh_casse = sl_casse = True
    tr = 0
    bull, bear = [], []          # zones : (type, bas, haut, date)
    hauts_libres, bas_libres = [], []   # liquidité : (prix, date)

    for i in range(n):
        j = i - w
        if j >= w:
            if h[j] == h[j - w:j + w + 1].max():
                dern_sh, i_sh, sh_casse = h[j], j, False
                hauts_libres.append((h[j], t[j]))
            if l[j] == l[j - w:j + w + 1].min():
                dern_sl, i_sl, sl_casse = l[j], j, False
                bas_libres.append((l[j], t[j]))

        ev = ""
        if not sh_casse and c[i] > dern_sh:
            ev = "CHoCH haussier" if tr == -1 else "BOS haussier"
            tr, sh_casse = 1, True
            if avec_zones:  # order block = dernière bougie baissière avant le déplacement
                for k in range(i - 1, max(min(i_sl, i_sh), i - 30) - 1, -1):
                    if c[k] < o[k]:
                        bull.append(("OB", l[k], h[k], t[k]))
                        break
        if not sl_casse and c[i] < dern_sl:
            ev = "CHoCH baissier" if tr == 1 else "BOS baissier"
            tr, sl_casse = -1, True
            if avec_zones:
                for k in range(i - 1, max(min(i_sl, i_sh), i - 30) - 1, -1):
                    if c[k] > o[k]:
                        bear.append(("OB", l[k], h[k], t[k]))
                        break

        if avec_zones and i >= 2 and not np.isnan(a[i]):
            if l[i] - h[i - 2] > cfg["fvg_min_atr"] * a[i]:
                bull.append(("FVG", h[i - 2], l[i], t[i - 1]))
            if l[i - 2] - h[i] > cfg["fvg_min_atr"] * a[i]:
                bear.append(("FVG", h[i], l[i - 2], t[i - 1]))
        # une zone est invalidée quand le prix clôture au-delà
        bull = [z for z in bull if c[i] >= z[1]][-cfg["zones_max"]:]
        bear = [z for z in bear if c[i] <= z[2]][-cfg["zones_max"]:]
        # une liquidité est « prise » dès qu'une mèche la dépasse
        hauts_libres = [x for x in hauts_libres if h[i] <= x[0]][-15:]
        bas_libres = [x for x in bas_libres if l[i] >= x[0]][-15:]

        sh[i], sl[i], tendance[i], evenement[i] = dern_sh, dern_sl, tr, ev
        if not np.isnan(dern_sh) and not np.isnan(dern_sl):
            rh[i] = max(dern_sh, h[i_sl:i + 1].max())
            rl[i] = min(dern_sl, l[i_sh:i + 1].min())
        zones_h[i], zones_b[i] = tuple(bull), tuple(bear)
        liq_h[i], liq_b[i] = tuple(hauts_libres), tuple(bas_libres)

    out = df.copy()
    out["atr"], out["sh"], out["sl"] = a, sh, sl
    out["range_haut"], out["range_bas"] = rh, rl
    out["tendance"], out["evenement"] = tendance, evenement
    out["zones_h"], out["zones_b"] = zones_h, zones_b
    out["liq_h"], out["liq_b"] = liq_h, liq_b
    return out


def niveaux_session(df5, cfg=CONFIG):
    """PDH/PDL (jour de trading clôturé à 17h New York), range asiatique (20h-00h NY), kill zones."""
    ny = df5.index.tz_convert("America/New_York")
    cle = (ny + pd.Timedelta(hours=7)).normalize().tz_localize(None)
    s = pd.DataFrame({"high": df5["high"].to_numpy(), "low": df5["low"].to_numpy(), "cle": cle}, index=df5.index)
    jour = s.groupby("cle").agg(h=("high", "max"), l=("low", "min"))
    jour_prec = jour.shift(1)
    s["pdh"] = s["cle"].map(jour_prec["h"])
    s["pdl"] = s["cle"].map(jour_prec["l"])
    asie = s[(ny.hour >= 20)].groupby("cle").agg(h=("high", "max"), l=("low", "min"))
    apres_asie = (ny.hour < 17)
    s["asie_h"] = np.where(apres_asie, s["cle"].map(asie["h"]), np.nan)
    s["asie_l"] = np.where(apres_asie, s["cle"].map(asie["l"]), np.nan)
    heure = ny.hour + ny.minute / 60
    kz = np.array([""] * len(s), dtype=object)
    for debut, fin, nom in cfg["kill_zones_ny"]:
        kz[(heure >= debut) & (heure < fin)] = nom
    s["kill_zone"] = kz
    return s[["pdh", "pdl", "asie_h", "asie_l", "kill_zone"]]


def fusionner_htf(df5, htf, prefixe, duree):
    """Attache à chaque bougie 5m l'état de la dernière bougie HTF déjà CLÔTURÉE."""
    gauche = pd.DataFrame({"cloture": df5.index + DUREES["5m"]})
    droite = htf.copy()
    droite["dispo"] = droite.index + duree
    droite = droite.drop(columns=["open", "high", "low", "close"]).add_prefix(prefixe)
    m = pd.merge_asof(gauche, droite.reset_index(drop=True), left_on="cloture",
                      right_on=prefixe + "dispo", direction="backward")
    m.index = df5.index
    return m.drop(columns=["cloture"])


def preparer(df5, cfg=CONFIG):
    sw = cfg["swing"]
    s5 = analyser_structure(df5, sw["5m"], avec_zones=False)
    tf = {"5m": s5}
    base = s5.copy()
    for nom in ("15m", "1h", "4h"):
        htf = analyser_structure(reechantillonner(df5, RESAMPLE[nom]), sw[nom])
        tf[nom] = htf
        base = base.join(fusionner_htf(df5, htf, f"{nom}_", DUREES[nom]))
    base = base.join(niveaux_session(df5, cfg))
    return base, tf

# ----------------------------------------------------------------------------
# Détection des setups (5m)
# ----------------------------------------------------------------------------
def _dans_zone(zones, bas, haut):
    if not isinstance(zones, tuple):
        return []
    return [z for z in zones if bas <= z[2] and haut >= z[1]]


def _egaux(liqs, prix, tol):
    if not isinstance(liqs, tuple):
        return False
    return sum(abs(p - prix) <= tol for p, _ in liqs) >= 2


def detecter_signaux(b, cfg=CONFIG, etat_final=None):
    n = len(b)
    h, l, c = b["high"].to_numpy(), b["low"].to_numpy(), b["close"].to_numpy()
    sh5, sl5, a5 = b["sh"].to_numpy(), b["sl"].to_numpy(), b["atr"].to_numpy()
    signaux = []
    sweep = {1: None, -1: None}
    prio = {"PDL": 4, "PDH": 4, "bas Asie": 3, "haut Asie": 3, "creux 15m": 2, "sommet 15m": 2,
            "creux 5m": 1, "sommet 5m": 1}

    for i in range(1, n):
        r = b.iloc[i]
        # 1) prises de liquidité
        refs = {1: [("PDL", r["pdl"]), ("bas Asie", r["asie_l"]), ("creux 15m", r["15m_sl"]), ("creux 5m", sl5[i - 1])],
                -1: [("PDH", r["pdh"]), ("haut Asie", r["asie_h"]), ("sommet 15m", r["15m_sh"]), ("sommet 5m", sh5[i - 1])]}
        for sens in (1, -1):
            prises = [(nom, v) for nom, v in refs[sens] if pd.notna(v) and
                      ((sens == 1 and l[i] < v < c[i]) or (sens == -1 and h[i] > v > c[i]))]
            if prises:
                nom, v = max(prises, key=lambda x: prio[x[0]])
                ancien = sweep[sens]
                if ancien is None or prio[nom] >= prio[ancien["ref"]] or i - ancien["i"] > 6:
                    sweep[sens] = {"i": i, "ref": nom, "niveau": v, "ext": l[i] if sens == 1 else h[i]}
            s = sweep[sens]
            if s is None:
                continue
            if i - s["i"] > cfg["sweep_validite"] or (sens == 1 and c[i] < s["niveau"]) or (sens == -1 and c[i] > s["niveau"]):
                sweep[sens] = None
                continue
            s["ext"] = min(s["ext"], l[i]) if sens == 1 else max(s["ext"], h[i])

            # 2) CHoCH 5m après le sweep
            niveau_choch = sh5[i] if sens == 1 else sl5[i]
            if np.isnan(niveau_choch):
                continue
            croise = (c[i] > niveau_choch >= c[i - 1]) if sens == 1 else (c[i] < niveau_choch <= c[i - 1])
            if not croise:
                continue
            sig = evaluer_setup(b, i, sens, s, cfg)
            sweep[sens] = None
            if sig:
                pause = cfg.get("pause_meme_sens_h", 0) * 12
                if pause and any(x["sens"] == sens and i - x["i"] < pause for x in signaux[-3:]):
                    continue        # même setup déjà signalé : un 2e ou 3e trade perdrait en même temps
                signaux.append(sig)
    if etat_final is not None:
        etat_final.update({k: (dict(v) if v else None) for k, v in sweep.items()})
    return signaux


def pre_alertes(b, cfg=CONFIG):
    """Setups en formation : sweep déjà fait dans le sens du biais, il ne manque que le CHoCH 5m.
    On calcule le plan comme si le CHoCH se faisait maintenant (entrée = niveau du CHoCH)."""
    sweeps = {}
    detecter_signaux(b, cfg, etat_final=sweeps)
    n = len(b)
    res = []
    for sens, sw in sweeps.items():
        if not sw:
            continue
        niveau = b["sh"].iat[-1] if sens == 1 else b["sl"].iat[-1]
        if pd.isna(niveau) or (sens == 1 and b["close"].iat[-1] >= niveau) or (sens == -1 and b["close"].iat[-1] <= niveau):
            continue
        b2 = b.copy()
        b2.iloc[-1, b2.columns.get_loc("close")] = niveau
        sig = evaluer_setup(b2, n - 1, sens, dict(sw), cfg)
        if sig:
            sig.update({"niveau_choch": niveau, "sweep_date": b.index[sw["i"]], "sweep_niveau": sw["niveau"],
                        "expire": b.index[sw["i"]] + cfg["sweep_validite"] * DUREES["5m"]})
            res.append(sig)
    return res


def texte_pre_alerte(p):
    achat = p["sens"] == 1
    cote = "au-dessus de" if achat else "en dessous de"
    raisons = [r for r in p["raisons"] if not r.startswith("sweep du")]
    return (f"⚠️ PRÉ-ALERTE XAUUSD {'ACHAT' if achat else 'VENTE'} possible | {heure_locale(p['sweep_date'])}\n"
            f"  Sweep du {p['raisons'][0].split('sweep du ')[1].split(' puis')[0]} fait ({p['sweep_niveau']:.2f}).\n"
            f"  Le signal sera confirmé si une bougie 5m clôture {cote} {p['niveau_choch']:.2f}.\n"
            f"  N'entre PAS avec un ordre stop (il se déclenche sur une simple mèche) : attends le signal confirmé.\n"
            f"  Plan si confirmé : entrée vers {p['niveau_choch']:.2f} | SL {p['sl']:.2f} "
            f"({abs(p['entree'] - p['sl']):.2f} $) | TP1 {p['tp1']:.2f} (R/R 1:{p['rr']:.1f}) | TP2 {p['tp2']:.2f}\n"
            f"  Confiance estimée {p['score']}/100 : {', '.join(raisons)}\n"
            f"  Annule si le prix clôture {'sous' if achat else 'au-dessus de'} {p['sweep_niveau']:.2f} "
            f"ou si rien ne se passe avant {heure_locale(p['expire'])}.")


def evaluer_setup(b, i, sens, s, cfg=CONFIG):
    r = b.iloc[i]
    raisons, score = [], 30
    t4, t1 = r["4h_tendance"], r["1h_tendance"]
    if cfg["biais_strict"]:
        if not (t4 == sens and t1 == sens):
            return None
    elif not (t1 == sens and t4 != -sens):
        return None
    if t4 == sens and t1 == sens:
        score += 15
        raisons.append("biais 4h et 1h alignés")
    else:
        raisons.append("biais 1h (4h neutre)")

    if cfg["kill_zones_obligatoires"] and not r["kill_zone"]:
        return None
    if r["kill_zone"]:
        score += 10
        raisons.append(f"kill zone {r['kill_zone']}")

    entree, ext = r["close"], s["ext"]
    # premium / discount et OTE sur le range 1h
    rh, rl = r["1h_range_haut"], r["1h_range_bas"]
    pos = (ext - rl) / (rh - rl) if pd.notna(rh) and pd.notna(rl) and rh > rl else np.nan
    if sens == -1 and pd.notna(pos):
        pos = 1 - pos            # pour une vente, 0 = au plus haut du range
    en_discount = pd.notna(pos) and pos <= 0.5
    zones_1h = _dans_zone(r["1h_zones_h" if sens == 1 else "1h_zones_b"], min(ext, entree), max(ext, entree))
    zones_15 = _dans_zone(r["15m_zones_h" if sens == 1 else "15m_zones_b"], min(ext, entree), max(ext, entree))
    if not (en_discount or zones_1h or zones_15):
        return None
    if en_discount:
        score += 10
        raisons.append(("discount" if sens == 1 else "premium") + f" du range 1h ({pos * 100:.0f} %)")
        if 0.21 <= pos <= 0.38:
            score += 10
            raisons.append("dans l'OTE Fibonacci 62-79 %")
    if zones_1h:
        score += 15
        raisons.append("réaction sur " + " + ".join(sorted({z[0] for z in zones_1h})) + " 1h")
    if zones_15:
        score += 10
        raisons.append("réaction sur " + " + ".join(sorted({z[0] for z in zones_15})) + " 15m")

    raisons.insert(0, f"sweep du {s['ref']} puis CHoCH 5m")
    if s["ref"] in ("PDL", "PDH", "bas Asie", "haut Asie"):
        score += 10
    liq_cote = r["1h_liq_b" if sens == 1 else "1h_liq_h"]
    if _egaux(liq_cote, s["niveau"], cfg["egalite_tolerance_atr"] * r["1h_atr"]):
        score += 5
        raisons.append("liquidité sur creux/sommets égaux")

    # stop et objectifs
    marge = max(cfg["sl_marge_atr"] * r["atr"], cfg.get("sl_marge_dollars", 0))
    sl = ext - sens * marge
    # un SL collé à la mèche du sweep est souvent repris par une 2e mèche : distance minimale en ATR 15m
    if cfg.get("sl_min_atr_15m") and pd.notna(r["15m_atr"]):
        sl_mini = entree - sens * cfg["sl_min_atr_15m"] * r["15m_atr"]
        sl = min(sl, sl_mini) if sens == 1 else max(sl, sl_mini)
    risque = abs(entree - sl)
    if risque <= 0 or risque > cfg["risque_max_atr_1h"] * r["1h_atr"]:
        return None
    cibles = []
    if sens == 1:
        cibles += [p for p, _ in (r["1h_liq_h"] or ())]
        cibles += [r["pdh"], r["asie_h"], r["4h_sh"]]
        cibles = sorted({x for x in cibles if pd.notna(x) and x > entree})
    else:
        cibles += [p for p, _ in (r["1h_liq_b"] or ())]
        cibles += [r["pdl"], r["asie_l"], r["4h_sl"]]
        cibles = sorted({x for x in cibles if pd.notna(x) and x < entree}, reverse=True)
    valides = [x for x in cibles if abs(x - entree) / risque >= cfg["rr_min"]]
    if valides and abs(valides[0] - entree) / risque <= cfg["rr_max"]:
        tp1 = valides[0]
        tp1_type = "liquidité"
    elif valides:
        tp1 = entree + sens * cfg["rr_max"] * risque
        tp1_type = f"plafond {cfg['rr_max']:g}R"
    else:
        tp1 = entree + sens * cfg["rr_min"] * risque
        tp1_type = f"théorique {cfg['rr_min']:g}R"
    suivants = [x for x in cibles if sens * (x - tp1) > 0]
    tp2 = suivants[0] if suivants else entree + sens * max(3.0, cfg["rr_min"] + 1) * risque
    rr = abs(tp1 - entree) / risque
    if rr >= 3:
        score += 5
    be = entree + sens * cfg["be_a_r"] * risque if cfg.get("be_a_r") else None
    return {"i": i, "date": b.index[i], "sens": sens, "entree": entree, "sl": sl, "tp1": tp1, "be": be,
            "tp2": tp2, "rr": rr, "tp1_type": tp1_type, "score": int(min(score, 100)), "raisons": raisons}

# ----------------------------------------------------------------------------
# Backtest
# ----------------------------------------------------------------------------
def backtest(b, signaux, spread=0.0):
    """spread en $ : coût retiré de chaque trade (le bot lit un prix moyen, le courtier facture l'écart)."""
    h, l = b["high"].to_numpy(), b["low"].to_numpy()
    res, fin_dernier = [], -1
    for s in signaux:
        if s["i"] <= fin_dernier:
            continue                  # un seul trade à la fois
        issue = None
        sens, sl, risque = s["sens"], s["sl"], abs(s["entree"] - s["sl"])
        cout = spread / risque
        be = s.get("be")
        for j in range(s["i"] + 1, len(b)):
            touche_sl = l[j] <= sl if sens == 1 else h[j] >= sl
            touche_tp = h[j] >= s["tp1"] if sens == 1 else l[j] <= s["tp1"]
            if touche_sl:             # prudence : SL compté en premier si les deux dans la même bougie
                issue = ((sl - s["entree"]) * sens / risque - cout, j)
                break
            if touche_tp:
                issue = (s["rr"] - cout, j)
                break
            if be is not None and (h[j] >= be if sens == 1 else l[j] <= be):
                sl, be = s["entree"], None    # break-even (actif à partir de la bougie suivante)
        if issue is None:
            break
        fin_dernier = issue[1]
        res.append({**s, "r": issue[0], "duree_h": (issue[1] - s["i"]) * 5 / 60})
    return pd.DataFrame(res)


def resume_backtest(t):
    if t.empty:
        return "Aucun trade clôturé sur la période."
    g, p = t.loc[t.r > 0, "r"].sum(), -t.loc[t.r < 0, "r"].sum()
    courbe = t["r"].cumsum()
    dd = (courbe - courbe.cummax()).min()
    nul = (t.r.abs() < 0.2).sum()
    return (f"Trades : {len(t)} | TP1 : {(t.r > 0.2).mean() * 100:.0f} % | SL : {(t.r < -0.2).mean() * 100:.0f} % | "
            f"break-even : {nul} | R/R moyen visé : {t.rr.mean():.2f} | "
            f"Total : {t.r.sum():+.1f} R | Profit factor : {g / p if p else float('inf'):.2f} | "
            f"Drawdown max : {dd:.1f} R")

# ----------------------------------------------------------------------------
# Affichage et alertes
# ----------------------------------------------------------------------------
def heure_locale(ts, cfg=CONFIG):
    return ts.tz_convert(cfg["fuseau_affichage"]).strftime("%d/%m %H:%M")


def texte_signal(s):
    sens = "ACHAT (long)" if s["sens"] == 1 else "VENTE (short)"
    return (f"XAUUSD {sens} | {heure_locale(s['date'])} | confiance {s['score']}/100\n"
            f"  Entrée {s['entree']:.2f} | SL {s['sl']:.2f} ({abs(s['entree'] - s['sl']):.2f} $)\n"
            f"  TP1 {s['tp1']:.2f} ({s['tp1_type']}, R/R 1:{s['rr']:.1f}) | TP2 {s['tp2']:.2f}\n"
            + (f"  Gestion : quand le prix atteint {s['be']:.2f}, remonte le SL à l'entrée ({s['entree']:.2f}).\n"
               if s.get("be") else "")
            + f"  Confluences : {', '.join(s['raisons'])}")


def nom_tendance(x):
    return {1: "HAUSSIER", -1: "BAISSIER"}.get(int(x) if pd.notna(x) else 0, "neutre")


def rapport(b, tf, signaux):
    r = b.iloc[-1]
    prix = r["close"]
    print(f"\n========= XAUUSD | {heure_locale(b.index[-1] + DUREES['5m'])} (heure {CONFIG['fuseau_affichage']}) =========")
    print(f"Prix : {prix:.2f} | Kill zone : {r['kill_zone'] or 'aucune'}")
    for nom in ("4h", "1h", "15m"):
        d = tf[nom]
        evts = d[d["evenement"] != ""]
        dernier = f"{evts['evenement'].iat[-1]} le {heure_locale(evts.index[-1])}" if len(evts) else "-"
        print(f"  {nom:>3} : {nom_tendance(d['tendance'].iat[-1]):9} | dernier événement : {dernier}")

    rh, rl = r["1h_range_haut"], r["1h_range_bas"]
    if pd.notna(rh) and rh > rl:
        pos = (prix - rl) / (rh - rl) * 100
        print(f"\nRange 1h : {rl:.2f} - {rh:.2f} | prix à {pos:.0f} % -> {'PREMIUM' if pos > 50 else 'DISCOUNT'}")
        haussier = r["1h_tendance"] >= 0
        fibs = [0.5, 0.618, 0.705, 0.79]
        txt = [f"{f * 100:g}%: {(rh - f * (rh - rl)) if haussier else (rl + f * (rh - rl)):.2f}" for f in fibs]
        print(f"  Fibonacci ({'retracement achat' if haussier else 'retracement vente'}) : " + " | ".join(txt))

    print("\nLiquidité :")
    f2 = lambda x: f"{x:.2f}" if pd.notna(x) else "-"
    print(f"  PDH {f2(r['pdh'])} | PDL {f2(r['pdl'])} | Asie haut {f2(r['asie_h'])} | Asie bas {f2(r['asie_l'])}")
    lh = sorted(p for p, _ in (r["1h_liq_h"] or ()) if p > prix)[:3]
    lb = sorted((p for p, _ in (r["1h_liq_b"] or ()) if p < prix), reverse=True)[:3]
    print(f"  Sommets 1h non pris : {', '.join(f'{x:.2f}' for x in lh) or '-'}")
    print(f"  Creux 1h non pris   : {', '.join(f'{x:.2f}' for x in lb) or '-'}")

    print("\nZones (OB / FVG) les plus proches :")
    for nom in ("1h", "15m"):
        zh = sorted(r[f"{nom}_zones_h"] or (), key=lambda z: abs(prix - z[2]))[:3]
        zb = sorted(r[f"{nom}_zones_b"] or (), key=lambda z: abs(prix - z[1]))[:3]
        print(f"  {nom:>3} haussières : " + (", ".join(f"{z[0]} {z[1]:.2f}-{z[2]:.2f}" for z in zh) or "-"))
        print(f"  {nom:>3} baissières : " + (", ".join(f"{z[0]} {z[1]:.2f}-{z[2]:.2f}" for z in zb) or "-"))

    print("\nSignal :")
    recents = [s for s in signaux if s["i"] >= len(b) - 6]
    if recents:
        print(texte_signal(recents[-1]))
    else:
        print("  Pas de setup valide sur les 30 dernières minutes. On attend un sweep + CHoCH dans le sens du biais.")
    if signaux:
        print("\nDerniers signaux :")
        for s in signaux[-5:]:
            print(f"  {heure_locale(s['date'])}  {'ACHAT' if s['sens'] == 1 else 'VENTE'} {s['entree']:.2f} "
                  f"SL {s['sl']:.2f} TP1 {s['tp1']:.2f}  ({s['score']}/100)")


def envoyer_telegram(texte):
    token, chat = os.environ.get("TELEGRAM_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return False
    try:
        import requests
        rep = requests.post(f"https://api.telegram.org/bot{token.strip()}/sendMessage",
                            data={"chat_id": chat.strip(), "text": texte}, timeout=10)
        if rep.ok:
            return True
        print("Telegram : envoi refusé :", rep.text, file=sys.stderr)
    except Exception as e:
        print("Telegram : échec de l'envoi :", type(e).__name__, file=sys.stderr)
    return False

# ----------------------------------------------------------------------------
# Calendrier économique (news USD à fort impact) : source gratuite ForexFactory
# ----------------------------------------------------------------------------
URL_CALENDRIER = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
# indicateurs pour lesquels un chiffre PLUS HAUT que prévu est mauvais pour le dollar (donc plutôt bon pour l'or)
INVERSES = ("unemployment", "jobless", "claims")
_cache_cal = {"t": None, "ev": []}


def calendrier_usd(impacts=("High",)):
    """Évènements USD de la semaine (liste de dicts avec 'date' en UTC). Liste vide si la source ne répond pas."""
    maintenant = pd.Timestamp.now(tz="UTC")
    if _cache_cal["t"] is not None and maintenant - _cache_cal["t"] < pd.Timedelta(hours=1):
        return _cache_cal["ev"]
    try:
        import requests
        brut = requests.get(URL_CALENDRIER, timeout=15, headers={"User-Agent": "bot-signaux"}).json()
        ev = []
        for e in brut:
            if e.get("country") == "USD" and e.get("impact") in impacts:
                ev.append({**e, "date": pd.Timestamp(e["date"]).tz_convert("UTC")})
        _cache_cal.update(t=maintenant, ev=sorted(ev, key=lambda e: e["date"]))
    except Exception as e:
        print("Calendrier économique indisponible :", type(e).__name__, file=sys.stderr)
        _cache_cal["t"] = maintenant   # on réessaiera dans une heure
    return _cache_cal["ev"]


def effet_or(titre):
    t = titre.lower()
    if any(k in t for k in ("fomc", "federal funds", "fed chair", "powell", "press conference", "minutes")):
        return "ton dur (taux hauts) -> or en baisse ; ton souple -> or en hausse"
    if any(k in t for k in INVERSES):
        return "plus haut que prévu -> or plutôt en hausse ; plus bas -> or plutôt en baisse"
    return "plus haut que prévu -> dollar fort, or plutôt en baisse ; plus bas -> or plutôt en hausse"


def texte_news_du_jour(jour=None):
    jour = (jour or pd.Timestamp.now(tz="UTC")).tz_convert(CONFIG["fuseau_affichage"]).date()
    ev = [e for e in calendrier_usd() if e["date"].tz_convert(CONFIG["fuseau_affichage"]).date() == jour]
    if not ev:
        return "📰 News USD à fort impact aujourd'hui : aucune. Marché plutôt technique."
    lignes = ["📰 News USD à fort impact aujourd'hui (volatilité forte sur l'or) :"]
    for e in ev:
        prev = f" | prévu {e['forecast']}" if e.get("forecast") else ""
        prec = f" | précédent {e['previous']}" if e.get("previous") else ""
        lignes.append(f"• {heure_locale(e['date'])[-5:]} {e['title']}{prev}{prec}\n   {effet_or(e['title'])}")
    lignes.append("Évite d'entrer juste avant ces annonces : le prix peut toucher ton SL puis repartir.")
    return "\n".join(lignes)


def news_proche(moment, minutes):
    """True si une news USD à fort impact tombe à moins de `minutes` de ce moment (avant ou après)."""
    return any(abs(e["date"] - moment) <= pd.Timedelta(minutes=minutes) for e in calendrier_usd())


def alerte_news(moment=None, avant_min=30, apres_min=30):
    """Texte d'avertissement si une news USD à fort impact tombe autour de ce moment."""
    moment = moment or pd.Timestamp.now(tz="UTC")
    proches = [e for e in calendrier_usd()
               if -pd.Timedelta(minutes=apres_min) <= e["date"] - moment <= pd.Timedelta(minutes=avant_min)]
    if not proches:
        return ""
    e = proches[0]
    ecart = int((e["date"] - moment).total_seconds() // 60)
    quand = f"dans {ecart} min" if ecart > 0 else (f"il y a {-ecart} min" if ecart < 0 else "maintenant")
    return f"\n  ⚠️ News à fort impact : {e['title']} à {heure_locale(e['date'])[-5:]} ({quand}). Volatilité forte, réduis le risque ou attends."


def resume_court(b, tf):
    r = b.iloc[-1]
    lignes = [f"Bot XAUUSD en ligne ✅ | {heure_locale(b.index[-1] + DUREES['5m'])}",
              f"Prix : {r['close']:.2f} | Kill zone : {r['kill_zone'] or 'aucune'}"]
    for nom in ("4h", "1h", "15m"):
        lignes.append(f"Biais {nom} : {nom_tendance(tf[nom]['tendance'].iat[-1])}")
    lignes.append("Tu recevras un message ici à chaque nouveau signal.")
    lignes.append("")
    lignes.append(texte_news_du_jour())
    return "\n".join(lignes)


def verifier_une_fois(b, signaux, fichier_etat, fenetre_min):
    """Une seule vérification (pour un lancement planifié en ligne) : envoie les signaux
    récents pas encore envoyés, et les note dans fichier_etat pour ne pas les renvoyer."""
    try:
        with open(fichier_etat, encoding="utf-8") as f:
            deja = set(json.load(f))
    except (FileNotFoundError, ValueError):
        deja = set()
    maintenant = pd.Timestamp.now(tz="UTC")
    limite = maintenant - pd.Timedelta(minutes=fenetre_min)
    prix = b["close"].iat[-1]
    nouveaux = 0
    for s in signaux:
        cle = s["date"].isoformat()
        if s["date"] >= limite and cle not in deja and s["score"] >= CONFIG["score_min_alerte"]:
            if CONFIG.get("bloquer_news_min") and news_proche(s["date"] + DUREES["5m"], CONFIG["bloquer_news_min"]):
                print(f"\nSignal du {heure_locale(s['date'])} ignoré : news à fort impact trop proche.")
                deja.add(cle)
                continue
            texte = ("✅ SIGNAL CONFIRMÉ " + texte_signal(s) + f"\n  Prix actuel {prix:.2f} : vérifie ton graphique avant d'entrer."
                     + alerte_news())
            print("\n*** NOUVEAU SIGNAL ***\n" + texte)
            envoyer_telegram(texte)
            deja.add(cle)
            nouveaux += 1
    cle_news = "news:" + maintenant.tz_convert(CONFIG["fuseau_affichage"]).strftime("%Y-%m-%d")
    if CONFIG.get("resume_news", True) and cle_news not in deja and os.environ.get("TELEGRAM_TOKEN"):
        if envoyer_telegram(texte_news_du_jour()):
            deja.add(cle_news)
    if CONFIG.get("pre_alertes", True):
        for p in pre_alertes(b):
            cle = f"pre:{p['sens']}:{p['sweep_date'].isoformat()}"
            # même sens déjà pré-alerté il y a moins de 2 h : c'est le même setup qui se prolonge, on ne renvoie pas
            recentes = [pd.Timestamp(d.split(":", 2)[2]) for d in deja if d.startswith(f"pre:{p['sens']}:")]
            if any(abs(p["sweep_date"] - d) < pd.Timedelta(hours=2) for d in recentes):
                continue
            if cle not in deja and p["score"] >= CONFIG["score_min_alerte"]:
                texte = texte_pre_alerte(p) + alerte_news(avant_min=90)
                print("\n*** PRÉ-ALERTE ***\n" + texte)
                envoyer_telegram(texte)
                deja.add(cle)
                nouveaux += 1
    # on oublie les signaux de plus de 7 jours pour garder le fichier petit
    vieux = (maintenant - pd.Timedelta(days=7)).isoformat()
    date_de = lambda cle: cle.split(":", 2)[2] if cle.startswith("pre:") else cle.removeprefix("news:")
    deja = sorted(d for d in deja if date_de(d) >= vieux)
    with open(fichier_etat, "w", encoding="utf-8") as f:
        json.dump(deja, f, indent=1)
    print(f"\nVérification terminée : {nouveaux} nouveau(x) signal(aux) envoyé(s).")

def sauver_etat_git(fichier):
    """En ligne (GitHub Actions) : enregistre le fichier des signaux envoyés dans le dépôt."""
    if os.environ.get("SAUVER_ETAT_GIT") != "1":
        return
    git = lambda *x: subprocess.run(["git", *x], capture_output=True, text=True)
    git("add", fichier)
    if git("diff", "--cached", "--quiet").returncode == 0:
        return
    git("commit", "-q", "-m", "Signaux envoyés")
    git("pull", "-q", "--rebase")
    r = git("push", "-q")
    if r.returncode:
        print("Sauvegarde git impossible :", r.stderr.strip(), file=sys.stderr)


def attendre_prochaine_bougie(marge_s=20):
    """Dort jusqu'à la clôture de la prochaine bougie 5m (+ une petite marge)."""
    maintenant = pd.Timestamp.now(tz="UTC")
    prochaine = maintenant.floor("5min") + pd.Timedelta(minutes=5, seconds=marge_s)
    time.sleep(max(1.0, (prochaine - maintenant).total_seconds()))

# ----------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Signaux XAUUSD ICT/SMC multi-unités (aide à la décision)")
    ap.add_argument("--source", choices=["mt5", "oanda", "twelvedata", "yahoo", "csv"], default="mt5")
    ap.add_argument("--symbole", default="XAUUSD", help="nom du symbole dans MT5 (ex. XAUUSD, XAUUSDm, GOLD)")
    ap.add_argument("--csv", help="fichier CSV en 1m ou 5m (time,open,high,low,close)")
    ap.add_argument("--decalage-serveur", type=int, help="décalage horaire du serveur MT5 par rapport à UTC (auto par défaut)")
    ap.add_argument("--jours", type=int, default=CONFIG["jours_historique"])
    ap.add_argument("--backtest", action="store_true")
    ap.add_argument("--sans-kill-zone", action="store_true", help="accepter les setups hors kill zones")
    ap.add_argument("--biais-souple", action="store_true", help="le biais 1h suffit si le 4h n'est pas contraire")
    ap.add_argument("--surveiller", action="store_true", help="vérifier en continu et alerter")
    ap.add_argument("--une-fois", action="store_true",
                    help="une vérification puis arrêt : envoie les nouveaux signaux (lancement planifié en ligne)")
    ap.add_argument("--etat", default="signaux_envoyes.json", help="fichier des signaux déjà envoyés (--une-fois)")
    ap.add_argument("--fenetre", type=int, default=45,
                    help="minutes pendant lesquelles un signal est encore envoyé (--une-fois)")
    ap.add_argument("--boucle-minutes", type=int, default=0,
                    help="avec --une-fois : recommence à chaque clôture de bougie 5m pendant N minutes")
    ap.add_argument("--fin-utc", type=int, default=21, help="heure UTC où la boucle s'arrête (défaut 21)")
    ap.add_argument("--score-min", type=int, help="score minimum pour envoyer une alerte (défaut CONFIG)")
    ap.add_argument("--test-telegram", action="store_true", help="envoie un message de test avec le prix et le biais")
    a = ap.parse_args()
    if a.sans_kill_zone:
        CONFIG["kill_zones_obligatoires"] = False
    if a.biais_souple:
        CONFIG["biais_strict"] = False
    if a.score_min is not None:
        CONFIG["score_min_alerte"] = a.score_min

    def charger():
        if a.source == "mt5":
            df = charger_mt5(a.jours, a.symbole, a.decalage_serveur)
        elif a.source == "oanda":
            df = charger_oanda(a.jours)
        elif a.source == "twelvedata":
            df = charger_twelvedata(a.jours)
        elif a.source == "yahoo":
            df = charger_yahoo(a.jours)
        else:
            df = charger_csv(a.csv)
        df = garder_bougies_cloturees(df) if a.source != "csv" else df
        if df.empty:
            sys.exit(f"Aucune bougie reçue de la source « {a.source} ». Réessaie plus tard.")
        return df

    df = charger()
    b, tf = preparer(df)
    signaux = detecter_signaux(b)
    rapport(b, tf, signaux)
    if a.test_telegram:
        if not (os.environ.get("TELEGRAM_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID")):
            sys.exit("TELEGRAM_TOKEN ou TELEGRAM_CHAT_ID manquant : vérifie les secrets.")
        if not envoyer_telegram(resume_court(b, tf)):
            sys.exit("Le message de test n'est pas parti : vérifie le token, le chat id, et que tu as appuyé sur Démarrer dans ton bot.")
        print("\nMessage de test envoyé sur Telegram.")
    if a.une_fois:
        verifier_une_fois(b, signaux, a.etat, a.fenetre)
        sauver_etat_git(a.etat)
        debut = pd.Timestamp.now(tz="UTC")
        fin = min(debut + pd.Timedelta(minutes=a.boucle_minutes), debut.normalize() + pd.Timedelta(hours=a.fin_utc))
        if a.boucle_minutes and debut + pd.Timedelta(minutes=5) < fin:
            envoyer_telegram(f"🟢 Bot XAUUSD en surveillance jusqu'à {heure_locale(fin)[-5:]} | prix {b['close'].iat[-1]:.2f} | "
                             f"biais 4h {nom_tendance(tf['4h']['tendance'].iat[-1])}, 1h {nom_tendance(tf['1h']['tendance'].iat[-1])}\n"
                             "Pas de message = pas de setup. Je t'écris dès qu'un sweep ou un signal apparaît.")
        while a.boucle_minutes and pd.Timestamp.now(tz="UTC") + pd.Timedelta(minutes=5) < fin:
            attendre_prochaine_bougie()
            try:
                if a.source == "twelvedata":   # une seule petite requête : on complète l'historique
                    neuf = charger_twelvedata(1, taille=30, max_requetes=1)
                    df = pd.concat([df, neuf])
                    df = df[~df.index.duplicated(keep="last")].sort_index()
                    df = garder_bougies_cloturees(df[df.index >= df.index[-1] - pd.Timedelta(days=a.jours)])
                else:
                    df = charger()
                b, tf = preparer(df)
                print(f"\n[{heure_locale(b.index[-1] + DUREES['5m'])}] prix {b['close'].iat[-1]:.2f}", end=" | ")
                verifier_une_fois(b, detecter_signaux(b), a.etat, a.fenetre)
                sauver_etat_git(a.etat)
            except (Exception, SystemExit) as e:
                print("Erreur, on réessaie à la prochaine bougie :", e, file=sys.stderr)
        return
    if a.backtest:
        t = backtest(b, signaux)
        print("\n================ Backtest ================")
        print(f"Période : {heure_locale(b.index[0])} -> {heure_locale(b.index[-1])}")
        print(resume_backtest(t))
        if not t.empty:
            vue = t.assign(date=t["date"].map(heure_locale), sens=t["sens"].map({1: "ACHAT", -1: "VENTE"}))
            print(vue[["date", "sens", "entree", "sl", "tp1", "rr", "score", "r"]].tail(15)
                  .to_string(index=False, float_format=lambda x: f"{x:.2f}"))
            for seuil in (60, 75):
                sous = t[t.score >= seuil]
                if len(sous):
                    print(f"  Score >= {seuil} : {len(sous)} trades, {(sous.r > 0).mean() * 100:.0f} % réussite, {sous.r.sum():+.1f} R")
    print("\n(Outil d'aide à la décision, pas un conseil financier.)")

    deja = {s["date"] for s in signaux}
    while a.surveiller:
        time.sleep(60)
        try:
            b, tf = preparer(charger())
            for s in detecter_signaux(b):
                if s["date"] not in deja and s["i"] >= len(b) - 2:
                    print("\n*** NOUVEAU SIGNAL ***\n" + texte_signal(s))
                    envoyer_telegram(texte_signal(s))
                deja.add(s["date"])
        except Exception as e:
            print("Erreur :", e, file=sys.stderr)


if __name__ == "__main__":
    main()
