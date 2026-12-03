# עדכון מחירים אוטומטי

הקובץ `daily-update.yml` מיועד ל-GitHub Actions.

## איך להפעיל

1. העלה את הפרויקט (כולל `compare.py` ואת התיקייה עם הנתונים) לריפו ב-GitHub.
2. שים את `daily-update.yml` בנתיב `.github/workflows/daily-update.yml`.
3. ב-GitHub: Settings → Actions → General → Allow all actions.
4. אפשר להריץ ידנית מ-Actions → Daily price update → Run workflow.

## מה הסקריפט עושה

`compare.py` כבר מוריד קבצי מחירים ומבצעים מהרשתות ומעלה אותם ל-Supabase דרך `cloud_sync` (פונקציית `gc_upload`).

## הערות

- הסקריפט כרגע תומך ב: ויקטורי, טיב טעם, רמי לוי, קרפור.
- כדי להוסיף שופרסל, חצי חינם, יוחננוף, אושר עד — צריך להוסיף אותם לרשימת ה-chains ב-`compare.py` עם מקור הקבצים שלהם.
- אם הסקריפט נכשל בסביבת Actions (למשל בגלל curl / תעודות), אפשר להעביר אותו ל-Railway או Render עם cron.

## בחירת סניף לפי עיר

באפליקציה (`index-technical.html`) בחירת הסניף כבר מעדיפה:
1. סניף ששמו מכיל את העיר
2. סניף אינטרנט / ליקוט
3. הסניף הראשון ברשת
