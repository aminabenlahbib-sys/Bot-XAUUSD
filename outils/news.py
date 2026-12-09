"""Affiche le résumé des news USD du jour et de la semaine (test du calendrier économique)."""
import sys
sys.argv = ["x"]
sys.path.insert(0, ".")
import bot_xauusd_smc as bot

ev = bot.calendrier_usd()
print(f"{len(ev)} news USD à fort impact cette semaine")
for e in ev:
    print(" ", bot.heure_locale(e["date"]), e["title"], e.get("forecast"), e.get("previous"))
print()
print(bot.texte_news_du_jour())
