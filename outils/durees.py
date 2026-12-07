"""Backtest sur l'historique Twelve Data : combien de temps les trades mettent pour toucher TP1 ou SL."""
import sys
sys.argv = ["x"]
sys.path.insert(0, ".")
import bot_xauusd_smc as bot

df = bot.garder_bougies_cloturees(bot.charger_twelvedata(60))
b, tf = bot.preparer(df)
t = bot.backtest(b, bot.detecter_signaux(b))
print(bot.resume_backtest(t))
for nom, sous in (("TP1 touché", t[t.r > 0]), ("SL touché", t[t.r < 0])):
    if len(sous):
        d = sous.duree_h
        print(f"{nom} : {len(sous)} trades | médiane {d.median():.1f} h | 25 % en moins de {d.quantile(.25):.1f} h | "
              f"75 % en moins de {d.quantile(.75):.1f} h | max {d.max():.1f} h")
print(t.assign(date=t["date"].map(bot.heure_locale))[["date", "sens", "rr", "r", "duree_h"]].to_string(index=False))

print("\nPar seuil de confiance (en ne prenant que les signaux au-dessus du seuil) :")
sig = bot.detecter_signaux(b)
for seuil in (0, 60, 70, 75, 80, 85, 90, 95):
    tt = bot.backtest(b, [s for s in sig if s["score"] >= seuil])
    if len(tt):
        print(f"  >= {seuil:3d} : {bot.resume_backtest(tt)}")
