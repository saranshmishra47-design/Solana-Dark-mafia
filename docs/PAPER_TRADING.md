# Paper trading guide

**Paper mode = nakli paisa, asli market data.** Kharid / bikri sirf Jupiter ke quote (bhaav) se ginti hoti hai;
koi transaction nahi bheja jaata. `copybot/net.py` ka paper lock swap, execute aur sendTransaction wale har raaste ko rokta hai.

## Pehle 2 hafte
- Roz `/stats` aur `/ladder` dekho. Hafte mein ek baar `--report` aur `--backtest`.
- 2 hafte (kam se kam 50 trades) se pehle koi badlav /approve mat karo: kam data pe sujhav galat ho sakte hain.
- Asli paisa lagane ka faisla is bot ka hissa nahi hai. Ye version sirf paper hai.

## Lanes
- **fast**: trusted / elite wallet ki kharid, turant (AI baad mein ~30 second mein dekhta hai).
- **research**: confidence 30+, AI "BUY" aur conviction 65+ (max_probability mein 72+).
- **rules**: AI key na ho to sirf rules se, confidence min_conf se upar.
- **moonshot**: 0.01 SOL ke chhote daav, max 5 khule, budget ka 5%.

## AI key ke bina
Bot poora chalta hai. Precision A+ check mein AI wali shart hata di jaati hai (baaki: 2+ strong sources, trend score).
AI key ho to roz ka kharcha `ai_daily_budget_usd` (default $5) se upar nahi jaata.

## Safety (har kharid se pehle)
Mint/freeze authority, Token-2022 fee / hook / delegate, honeypot (bikri ka quote), RugCheck, insider holders,
nakli volume, copycat token, bonding curve, holder count, liquidity. Koi check poora na ho = kharid nahi.

## Agar kuch toote
- State file kharab: bot `.bak` se chalta hai. Dono kharab: `run.py --restore backups/<file>.zip`.
- 10 baar bikri fail ya pair 3 baar gayab: position write-off (nuksaan maan liya jaata hai).
- `data/STOP` file banao ya /stopbot: naye trade band.
