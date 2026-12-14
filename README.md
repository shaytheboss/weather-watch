# weather-watch

משיכה אוטומטית של תחזיות טמפרטורה מ-Open-Meteo לשש ערים, דרך GitHub Actions.

## מה רץ
- `.github/workflows/fetch.yml` רץ פעמיים בשעה, בדקות 07 ו-37 (UTC), ואפשר גם להריץ ידנית (Run workflow).
- `scripts/fetch.py` (Python בלי ספריות חיצוניות) קורא את קובצי ה-meta של 7 מודלים. אם יצאה ריצה חדשה של מודל כלשהו, או שזו שעת הגיבוי של UKMO (01/07/13/19 UTC), או שהמשיכה הקודמת נכשלה, הוא מושך את כל שש הערים.
- המודלים בתחזית: ecmwf_ifs025, gfs, icon, jma, gem, meteofrance, ukmo, cma.
- נשמר commit רק כשמשהו השתנה.

## הקבצים
- `data/meta.json`: לכל מודל זמן האתחול, זמן הזמינות, מתי הסקריפט ראה אותו לראשונה, והיסטוריה של 60 הריצות האחרונות `[init, availability, first_seen]` (שניות UTC).
- `data/<City>.json`: התשובה הגולמית של ה-API (hourly + daily). הערים: MexicoCity, SaoPaulo, Madrid, BuenosAires, London, Panama.
- `data/status.json`: מתי היה השינוי האחרון, מה השתנה, ושגיאה אם הייתה.

כתובות לקריאה:
`https://raw.githubusercontent.com/shaytheboss/weather-watch/main/data/<file>.json`
