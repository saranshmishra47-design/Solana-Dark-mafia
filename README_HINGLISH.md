# Project Dark Mafia bot (v1-million, sirf PAPER mode)

Ye bot Solana meme coins pe nazar rakhta hai, achhe wallets ki kharid copy karta hai, scam / rug pakadta hai,
aur sab kuch **nakli paise** se karta hai. Isme koi wallet, private key ya asli paisa nahi lagta.
Bot ke andar asli trade bhejne ka code hai hi nahi (`python run.py --safety` iska saboot deta hai).

## Server pe chalana (ek baar)
1. Ubuntu 24.04 server lo (jaise DigitalOcean ka $6/mahina wala 1 GB, Bangalore).
2. Bot ka folder server pe lao, uske andar jao aur chalao:
   `sudo bash deploy/install.sh`
3. Wo keys poochega (Helius link, Telegram token, chat id, AI key). Jo na ho, Enter dabao.
4. Sab check theek hue to bot khud chal jaata hai aur server restart hone pe bhi chalta rehta hai.

## Kaam ki commands (server pe, `/opt/darkmafia` folder mein)
| Command | Kya karta hai |
|---|---|
| `.venv/bin/python run.py --readiness` | 14 checks, "PAPER TRADING READY" |
| `.venv/bin/python run.py --report` | poora hisaab |
| `.venv/bin/python run.py --dashboard` | `data/dashboard.html` banata hai |
| `.venv/bin/python run.py --backup` | data ka zip (roz raat 3:30 apne aap bhi) |
| `sudo systemctl stop darkmafia` | bot band |

Telegram pe: /status /positions /stats /ladder /health /brain /moi /ai /proposals /approve /pause /resume /stopbot

## Bot khud kaise seekhta hai
- Har token (liya ya chhoda) ka 1 min se 24 ghante tak price dekhta hai (MOI).
- Isse sujhav banata hai (stop-loss, confidence wagairah). **Sujhav tabhi lagu hota hai jab tum /approve likho.**
- Pro Brain aur Tuner sirf "shadow" mein seekhte hain: wo trade nahi badalte, sirf report dete hain.

Aur jaankari: `docs/PAPER_TRADING.md`, `docs/MILLION_ROADMAP.md`.
