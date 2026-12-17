"""Compare, sur le même historique, les anciens réglages du bot et les nouveaux (avec un coût de spread).
Lancement : onglet Actions > Analyse durées > Run workflow (choisir la branche)."""
import sys
sys.argv = ["x"]
sys.path.insert(0, ".")
import bot_xauusd_smc as bot

SPREAD = 0.3   # $ par trade (écart achat/vente typique sur l'or)
ANCIENS = {"rr_max": 5.0, "sl_marge_atr": 0.1, "sl_marge_dollars": 0, "sl_min_atr_15m": 0,
           "be_a_r": 0, "pause_meme_sens_h": 0}
VARIANTES = [
    ("Anciens réglages", ANCIENS),
    ("Anciens + SL plus large seulement", {**ANCIENS, "sl_marge_atr": 0.3, "sl_marge_dollars": 0.8, "sl_min_atr_15m": 1.0}),
    ("Anciens + TP1 plafonné à 3R seulement", {**ANCIENS, "rr_max": 3.0}),
    ("Anciens + break-even à 1R seulement", {**ANCIENS, "be_a_r": 1.0}),
    ("Anciens + pause 3 h même sens seulement", {**ANCIENS, "pause_meme_sens_h": 3}),
    ("Nouveaux réglages (tout)", {}),
]

df = bot.garder_bougies_cloturees(bot.charger_twelvedata(60))
b, tf = bot.preparer(df)
print(f"Période : {bot.heure_locale(b.index[0])} -> {bot.heure_locale(b.index[-1])} | spread compté : {SPREAD} $\n")
for nom, diff in VARIANTES:
    cfg = {**bot.CONFIG, **diff}
    sig = bot.detecter_signaux(b, cfg)
    for seuil in (0, 85):
        t = bot.backtest(b, [s for s in sig if s["score"] >= seuil], spread=SPREAD)
        print(f"{nom:42} score>={seuil:2d} : {bot.resume_backtest(t)}")
        if seuil == 0 and len(t):
            perdus = t[t.r < -0.2]
            if len(perdus):
                print(f"{'':42}   SL touché en {perdus.duree_h.median():.1f} h (médiane), risque médian {(t.entree - t.sl).abs().median():.2f} $")
    print()
