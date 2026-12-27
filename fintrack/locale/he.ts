<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE TS>
<!--
  Hebrew for FinTrack Local (work package S53).

  Read at startup by fintrack/ui/i18n/catalogue.py, which parses this
  XML directly rather than a .qm compiled from it: a translation that
  only exists after running lrelease is a translation that vanishes on
  a machine without the Qt tools, and the application comes up in
  English with nobody told why.

  Numbers stay Latin throughout, per docs/DESIGN.md section 10. A test
  enforces that: any Eastern Arabic or Devanagari digit in here fails
  the suite.

  The wording has not been reviewed by a native speaker. See the S53
  note in the build log.
-->
<TS version="2.1" language="he_IL" sourcelanguage="en">
<context>
    <name>FinTrack</name>
    <message>
        <source>(none)</source>
        <translation>(ללא)</translation>
    </message>
    <message>
        <source>+{count} more</source>
        <translation>+עוד {count}</translation>
    </message>
    <message>
        <source>A PDF cannot show Hebrew: the fonts every reader is guaranteed to have cannot encode it, so Hebrew names will appear as question marks. CSV and XLSX keep them. Write the PDF anyway?</source>
        <translation>קובץ PDF אינו יכול להציג עברית: הגופנים שכל קורא מובטח שיהיו לו אינם מסוגלים לקודד אותה, ולכן שמות בעברית יופיעו כסימני שאלה. CSV ו-XLSX שומרים עליהם. לכתוב בכל זאת קובץ PDF?</translation>
    </message>
    <message>
        <source>A backup is a copy of the encrypted file and opens with the passphrase it had when it was taken, not the current one.</source>
        <translation>גיבוי הוא עותק של הקובץ המוצפן, והוא נפתח עם הסיסמה שהייתה בתוקף בזמן שנוצר - לא עם הסיסמה הנוכחית.</translation>
    </message>
    <message>
        <source>A backup only opens with this application. An export is plain JSON that anything can read - which also means anyone who finds the file can read it, so keep it somewhere you would keep a bank statement.</source>
        <translation>גיבוי נפתח רק באמצעות יישום זה. ייצוא הוא JSON פשוט שכל תוכנה יכולה לקרוא - ומשמעות הדבר שגם כל מי שימצא את הקובץ יוכל לקרוא אותו, לכן שמרו אותו במקום שבו הייתם שומרים דף חשבון בנק.</translation>
    </message>
    <message>
        <source>A card's balance is what is owed on it and has not been settled yet.</source>
        <translation>יתרת הכרטיס היא הסכום שנצבר בו וטרם חויב בפועל.</translation>
    </message>
    <message>
        <source>A card, a current account, a savings account - whatever the statement comes from.</source>
        <translation>כרטיס, חשבון עובר ושב, חשבון חיסכון - כל מקור שממנו מגיע דף החשבון.</translation>
    </message>
    <message>
        <source>A day shows what was bought on it. A card purchase appears on the day you bought it, not the day the card is settled.</source>
        <translation>כל יום מציג את מה שנקנה בו. קנייה בכרטיס מופיעה ביום הקנייה, ולא ביום שבו הכרטיס מחויב.</translation>
    </message>
    <message>
        <source>A folder on this machine, or on a drive you plug in</source>
        <translation>תיקייה במחשב הזה, או בכונן חיצוני שמחברים</translation>
    </message>
    <message>
        <source>A password cannot be empty.</source>
        <translation>לא ניתן להשאיר את הסיסמה ריקה.</translation>
    </message>
    <message>
        <source>A purchase is written as a negative number</source>
        <translation>רכישה נרשמת כמספר שלילי</translation>
    </message>
    <message>
        <source>A total that looks too small usually means a statement has not been imported yet.</source>
        <translation>סכום שנראה נמוך מדי מעיד בדרך כלל על דף חשבון שטרם נטען.</translation>
    </message>
    <message>
        <source>A week starts on</source>
        <translation>שבוע מתחיל ביום</translation>
    </message>
    <message>
        <source>About this screen</source>
        <translation>על המסך הזה</translation>
    </message>
    <message>
        <source>Account</source>
        <translation>חשבון</translation>
    </message>
    <message>
        <source>Accounts</source>
        <translation>חשבונות</translation>
    </message>
    <message>
        <source>Add a part</source>
        <translation>הוספת חלק</translation>
    </message>
    <message>
        <source>Add an account</source>
        <translation>הוספת חשבון</translation>
    </message>
    <message>
        <source>Add another</source>
        <translation>הוספת עוד</translation>
    </message>
    <message>
        <source>Add your accounts</source>
        <translation>הוספת החשבונות שלכם</translation>
    </message>
    <message>
        <source>Added</source>
        <translation>נוסף</translation>
    </message>
    <message>
        <source>Alerts</source>
        <translation>התראות</translation>
    </message>
    <message>
        <source>All accounts</source>
        <translation>כל החשבונות</translation>
    </message>
    <message>
        <source>All alerts</source>
        <translation>כל ההתראות</translation>
    </message>
    <message>
        <source>All categories</source>
        <translation>כל הקטגוריות</translation>
    </message>
    <message>
        <source>All dates</source>
        <translation>כל התאריכים</translation>
    </message>
    <message>
        <source>Amount</source>
        <translation>סכום</translation>
    </message>
    <message>
        <source>An alert is a reading of your own rows, never advice about what to do.</source>
        <translation>התראה היא קריאה של השורות שלכם, ולעולם אינה ייעוץ כיצד לנהוג.</translation>
    </message>
    <message>
        <source>An empty list is the normal state and means nothing was found.</source>
        <translation>רשימה ריקה היא המצב הרגיל, ומשמעותה שלא נמצא דבר.</translation>
    </message>
    <message>
        <source>An export is plain and unencrypted. It is yours to take elsewhere, and worth keeping somewhere safe.</source>
        <translation>ייצוא נשמר בצורה פשוטה ולא מוצפנת. הוא שלכם לקחת לכל מקום, וכדאי לשמור אותו במקום בטוח.</translation>
    </message>
    <message>
        <source>An exported file is not encrypted. Anybody who opens it can read it. Export anyway?</source>
        <translation>קובץ מיוצא אינו מוצפן. כל מי שיפתח אותו יוכל לקרוא אותו. לייצא בכל זאת?</translation>
    </message>
    <message>
        <source>An opening balance is what the account held on the day you start tracking it. It can be left blank and set later.</source>
        <translation>יתרת פתיחה היא הסכום שהיה בחשבון ביום שבו התחלת לעקוב אחריו. אפשר להשאיר ריק ולהשלים מאוחר יותר.</translation>
    </message>
    <message>
        <source>Anyone using this Windows account can then open your finances without the password. The file stays encrypted everywhere else - on a backup drive, on another computer, in anybody else's hands.</source>
        <translation>כל מי שמשתמש בחשבון Windows הזה יוכל לפתוח את הנתונים הכספיים שלכם בלי הסיסמה. הקובץ נשאר מוצפן בכל מקום אחר - בכונן גיבוי, במחשב אחר, ובידי כל אדם אחר.</translation>
    </message>
    <message>
        <source>Anyone using this Windows account can then open your finances without the password. The file stays encrypted everywhere else.</source>
        <translation>כל מי שמשתמש בחשבון Windows הזה יוכל לפתוח את הנתונים הכספיים שלכם בלי הסיסמה. הקובץ נשאר מוצפן בכל מקום אחר.</translation>
    </message>
    <message>
        <source>Appearance</source>
        <translation>מראה</translation>
    </message>
    <message>
        <source>Apply</source>
        <translation>החלה</translation>
    </message>
    <message>
        <source>Assigned</source>
        <translation>הוקצה</translation>
    </message>
    <message>
        <source>Back</source>
        <translation>חזרה</translation>
    </message>
    <message>
        <source>Back</source>
        <translation>חזרה</translation>
    </message>
    <message>
        <source>Back to the screen you came from (Alt+Left)</source>
        <translation>חזרה למסך שממנו הגעת (Alt+Left)</translation>
    </message>
    <message>
        <source>Back up</source>
        <translation>גיבוי</translation>
    </message>
    <message>
        <source>Back up now</source>
        <translation>גיבוי עכשיו</translation>
    </message>
    <message>
        <source>Backed up to</source>
        <translation>גובה אל</translation>
    </message>
    <message>
        <source>Backup</source>
        <translation>גיבוי</translation>
    </message>
    <message>
        <source>Backups taken before this change still open with the old password. Changing it here does not change them.</source>
        <translation>גיבויים שנעשו לפני השינוי הזה עדיין נפתחים עם משפט הסיסמה הישן. שינוי כאן אינו משנה אותם.</translation>
    </message>
    <message>
        <source>Backups to keep</source>
        <translation>כמה גיבויים לשמור</translation>
    </message>
    <message>
        <source>Balance at the end of the month</source>
        <translation>היתרה בסוף החודש</translation>
    </message>
    <message>
        <source>Browse...</source>
        <translation>עיון...</translation>
    </message>
    <message>
        <source>Budget</source>
        <translation>תקציב</translation>
    </message>
    <message>
        <source>Budgeting by</source>
        <translation>שיטת תקצוב</translation>
    </message>
    <message>
        <source>By account</source>
        <translation>לפי חשבון</translation>
    </message>
    <message>
        <source>By category</source>
        <translation>לפי קטגוריה</translation>
    </message>
    <message>
        <source>By charge date</source>
        <translation>לפי תאריך חיוב</translation>
    </message>
    <message>
        <source>By merchant</source>
        <translation>לפי בית עסק</translation>
    </message>
    <message>
        <source>By month</source>
        <translation>לפי חודש</translation>
    </message>
    <message>
        <source>By person</source>
        <translation>לפי אדם</translation>
    </message>
    <message>
        <source>By purchase date</source>
        <translation>לפי תאריך רכישה</translation>
    </message>
    <message>
        <source>By tag</source>
        <translation>לפי תווית</translation>
    </message>
    <message>
        <source>Calendar</source>
        <translation>לוח שנה</translation>
    </message>
    <message>
        <source>Cancel</source>
        <translation>ביטול</translation>
    </message>
    <message>
        <source>Caps sets a ceiling for each category. Envelope adds a total at the top so you can assign your income until nothing is left over. Budgets are monthly, and there are no sinking funds or savings goals yet.</source>
        <translation>"תקרות" קובע תקרה לכל קטגוריה. "מעטפות" מוסיף סיכום בראש המסך כדי שתוכלו לחלק את ההכנסה עד שלא נשאר דבר. התקציבים הם חודשיים, ועדיין אין קרנות ייעודיות או יעדי חיסכון.</translation>
    </message>
    <message>
        <source>Carried in</source>
        <translation>הועבר פנימה</translation>
    </message>
    <message>
        <source>Cash</source>
        <translation>מזומן</translation>
    </message>
    <message>
        <source>Categorise</source>
        <translation>סיווג</translation>
    </message>
    <message>
        <source>Category</source>
        <translation>קטגוריה</translation>
    </message>
    <message>
        <source>Change category</source>
        <translation>שינוי קטגוריה</translation>
    </message>
    <message>
        <source>Change password</source>
        <translation>שינוי משפט סיסמה</translation>
    </message>
    <message>
        <source>Change the period and the grouping at the top; every figure below follows them.</source>
        <translation>שנו את התקופה ואת אופן הקיבוץ בראש המסך; כל הנתונים שמתחת משתנים בהתאם.</translation>
    </message>
    <message>
        <source>Charged</source>
        <translation>חויב</translation>
    </message>
    <message>
        <source>Chart</source>
        <translation>תרשים</translation>
    </message>
    <message>
        <source>Check against a statement</source>
        <translation>בדיקה מול דף חשבון</translation>
    </message>
    <message>
        <source>Check against the statement to compare the balance here with the one the bank printed.</source>
        <translation>בדיקה מול דף החשבון משווה בין היתרה כאן ובין היתרה שהבנק הדפיס.</translation>
    </message>
    <message>
        <source>Check {}</source>
        <translation>בדיקת {}</translation>
    </message>
    <message>
        <source>Choose a category to see what else it could apply to.</source>
        <translation>בחרו קטגוריה כדי לראות על מה עוד היא יכולה לחול.</translation>
    </message>
    <message>
        <source>Choose a password</source>
        <translation>בחירת משפט סיסמה</translation>
    </message>
    <message>
        <source>Choose a statement</source>
        <translation>בחירת דף חשבון</translation>
    </message>
    <message>
        <source>Choose one transaction to split. A split divides one amount.</source>
        <translation>בחרו עסקה אחת לפיצול. פיצול מחלק סכום אחד.</translation>
    </message>
    <message>
        <source>Choose the statements to import</source>
        <translation>בחירת דפי החשבון לייבוא</translation>
    </message>
    <message>
        <source>Clear the category</source>
        <translation>ניקוי הקטגוריה</translation>
    </message>
    <message>
        <source>Click a category cell to change it. The choice is remembered for that merchant, so the rows that follow file themselves.</source>
        <translation>לחצו על תא הקטגוריה כדי לשנות אותו. הבחירה נשמרת עבור אותו בית עסק, כך שהשורות הבאות יסווגו מעצמן.</translation>
    </message>
    <message>
        <source>Click a day to see its rows. Back, beside the title, returns to the month.</source>
        <translation>לחצו על יום כדי לראות את השורות שלו. "חזרה", לצד הכותרת, מחזיר לתצוגת החודש.</translation>
    </message>
    <message>
        <source>Close</source>
        <translation>סגירה</translation>
    </message>
    <message>
        <source>Closing balance on your statement</source>
        <translation>יתרת סגירה בדף החשבון שלכם</translation>
    </message>
    <message>
        <source>Coming up</source>
        <translation>מה צפוי</translation>
    </message>
    <message>
        <source>Continue</source>
        <translation>המשך</translation>
    </message>
    <message>
        <source>Count a month by</source>
        <translation>ספירת חודש לפי</translation>
    </message>
    <message>
        <source>Count the month</source>
        <translation>ספירת החודש</translation>
    </message>
    <message>
        <source>Create a FinTrack database</source>
        <translation>יצירת מסד נתונים של FinTrack</translation>
    </message>
    <message>
        <source>Credit card</source>
        <translation>כרטיס אשראי</translation>
    </message>
    <message>
        <source>Current account</source>
        <translation>עובר ושב</translation>
    </message>
    <message>
        <source>Current password</source>
        <translation>משפט הסיסמה הנוכחי</translation>
    </message>
    <message>
        <source>Dark</source>
        <translation>כהה</translation>
    </message>
    <message>
        <source>Detect automatically</source>
        <translation>זיהוי אוטומטי</translation>
    </message>
    <message>
        <source>Dismiss</source>
        <translation>ביטול התראה</translation>
    </message>
    <message>
        <source>Divide equally</source>
        <translation>חלוקה שווה</translation>
    </message>
    <message>
        <source>Download a statement from your bank or card as CSV or Excel and open it here. Nothing is written until you have seen what it found.</source>
        <translation>הורידו דף חשבון מהבנק או מחברת האשראי כקובץ CSV או Excel ופתחו אותו כאן. שום דבר לא נכתב עד שתראו מה נמצא.</translation>
    </message>
    <message>
        <source>Drop statement files here, or browse. A folder is fine.</source>
        <translation>גררו לכאן קובצי דפי חשבון, או עיינו. גם תיקייה מתאימה.</translation>
    </message>
    <message>
        <source>Each account you hold, what is in it, and whether it still agrees.</source>
        <translation>כל חשבון שברשותכם, מה יש בו, והאם הוא עדיין תואם לדף החשבון.</translation>
    </message>
    <message>
        <source>Each alert says what it found and why it matters, and nothing is raised twice.</source>
        <translation>כל התראה מציינת מה נמצא ומדוע הדבר חשוב, ושום התראה אינה מוצגת פעמיים.</translation>
    </message>
    <message>
        <source>Every day</source>
        <translation>כל יום</translation>
    </message>
    <message>
        <source>Every month</source>
        <translation>כל חודש</translation>
    </message>
    <message>
        <source>Every row from every statement you have imported, in one list.</source>
        <translation>כל שורה מכל דף חשבון שטענתם, ברשימה אחת.</translation>
    </message>
    <message>
        <source>Every transaction has to belong to an account, and there are none yet. Add one now?</source>
        <translation>כל עסקה חייבת להשתייך לחשבון, ועדיין אין אף אחד. להוסיף חשבון עכשיו?</translation>
    </message>
    <message>
        <source>Every week</source>
        <translation>כל שבוע</translation>
    </message>
    <message>
        <source>Everything exported to</source>
        <translation>הכול יוצא אל</translation>
    </message>
    <message>
        <source>Everything stays on this computer, encrypted with this password. Nothing is sent anywhere.</source>
        <translation>הכול נשאר במחשב הזה, מוצפן עם משפט הסיסמה הזה. שום דבר לא נשלח לשום מקום.</translation>
    </message>
    <message>
        <source>Everything stays on this computer, encrypted with your passphrase. Nothing is sent anywhere.</source>
        <translation>הכול נשאר במחשב הזה, מוצפן בסיסמה שלכם. שום דבר אינו נשלח לשום מקום.</translation>
    </message>
    <message>
        <source>Everything that was flagged has been dealt with.</source>
        <translation>כל מה שסומן טופל.</translation>
    </message>
    <message>
        <source>Explain what this screen shows</source>
        <translation>הסבר על מה שמוצג במסך הזה</translation>
    </message>
    <message>
        <source>Export</source>
        <translation>ייצוא</translation>
    </message>
    <message>
        <source>Export everything</source>
        <translation>ייצוא הכול</translation>
    </message>
    <message>
        <source>Export everything to JSON</source>
        <translation>ייצוא הכול ל-JSON</translation>
    </message>
    <message>
        <source>Export the report</source>
        <translation>ייצוא הדוח</translation>
    </message>
    <message>
        <source>Export writes exactly what is on screen - the same rows, the same period.</source>
        <translation>הייצוא כותב בדיוק את מה שמוצג על המסך - אותן שורות, אותה תקופה.</translation>
    </message>
    <message>
        <source>Exported to</source>
        <translation>יוצא אל</translation>
    </message>
    <message>
        <source>FinTrack Local</source>
        <translation>FinTrack Local</translation>
    </message>
    <message>
        <source>FinTrack database</source>
        <translation>מסד נתונים של FinTrack</translation>
    </message>
    <message>
        <source>Find a category</source>
        <translation>חיפוש קטגוריה</translation>
    </message>
    <message>
        <source>Find a tag, or type a new one</source>
        <translation>חיפוש תווית, או הקלדת תווית חדשה</translation>
    </message>
    <message>
        <source>Finish</source>
        <translation>סיום</translation>
    </message>
    <message>
        <source>For information</source>
        <translation>לידיעה</translation>
    </message>
    <message>
        <source>Friday</source>
        <translation>יום שישי</translation>
    </message>
    <message>
        <source>From</source>
        <translation>מ־</translation>
    </message>
    <message>
        <source>Group by</source>
        <translation>קיבוץ לפי</translation>
    </message>
    <message>
        <source>How the application behaves, and what happens to your data.</source>
        <translation>כיצד היישום מתנהג, ומה קורה לנתונים שלכם.</translation>
    </message>
    <message>
        <source>I have written the recovery key down</source>
        <translation>רשמתי את מפתח השחזור</translation>
    </message>
    <message>
        <source>I understand that a lost password cannot be recovered</source>
        <translation>אני מבין שלא ניתן לשחזר משפט סיסמה שאבד</translation>
    </message>
    <message>
        <source>Import</source>
        <translation>ייבוא</translation>
    </message>
    <message>
        <source>Import a JSON export</source>
        <translation>ייבוא קובץ JSON מיוצא</translation>
    </message>
    <message>
        <source>Import a statement</source>
        <translation>ייבוא דף חשבון</translation>
    </message>
    <message>
        <source>Import a statement (Ctrl+I)</source>
        <translation>ייבוא דף חשבון (Ctrl+I)</translation>
    </message>
    <message>
        <source>Import a statement and your transactions will be here.</source>
        <translation>ייבאו דף חשבון והתנועות שלכם יופיעו כאן.</translation>
    </message>
    <message>
        <source>Import statements</source>
        <translation>ייבוא דפי חשבון</translation>
    </message>
    <message>
        <source>Imported from</source>
        <translation>יובא מתוך</translation>
    </message>
    <message>
        <source>Importing the same statement twice adds nothing: a row already held is recognised and skipped.</source>
        <translation>טעינת אותו דף חשבון פעמיים אינה מוסיפה דבר: שורה שכבר קיימת מזוהה ומדולגת.</translation>
    </message>
    <message>
        <source>Importing {}</source>
        <translation>מייבא את {}</translation>
    </message>
    <message>
        <source>Income to assign</source>
        <translation>הכנסה להקצאה</translation>
    </message>
    <message>
        <source>Into which folder</source>
        <translation>לאיזו תיקייה</translation>
    </message>
    <message>
        <source>Investment</source>
        <translation>השקעה</translation>
    </message>
    <message>
        <source>Kind of account</source>
        <translation>סוג חשבון</translation>
    </message>
    <message>
        <source>Large</source>
        <translation>גדול</translation>
    </message>
    <message>
        <source>Larger</source>
        <translation>גדול יותר</translation>
    </message>
    <message>
        <source>Largest</source>
        <translation>הגדול ביותר</translation>
    </message>
    <message>
        <source>Last 12 months</source>
        <translation>12 החודשים האחרונים</translation>
    </message>
    <message>
        <source>Last 3 months</source>
        <translation>3 החודשים האחרונים</translation>
    </message>
    <message>
        <source>Last 6 months</source>
        <translation>6 החודשים האחרונים</translation>
    </message>
    <message>
        <source>Last month</source>
        <translation>החודש שעבר</translation>
    </message>
    <message>
        <source>Later</source>
        <translation>מאוחר יותר</translation>
    </message>
    <message>
        <source>Light</source>
        <translation>בהיר</translation>
    </message>
    <message>
        <source>Loan</source>
        <translation>הלוואה</translation>
    </message>
    <message>
        <source>Map the columns of {}</source>
        <translation>מיפוי העמודות של {}</translation>
    </message>
    <message>
        <source>Max</source>
        <translation>מקסימום</translation>
    </message>
    <message>
        <source>Merchant</source>
        <translation>בית עסק</translation>
    </message>
    <message>
        <source>Min</source>
        <translation>מינימום</translation>
    </message>
    <message>
        <source>Monday</source>
        <translation>יום שני</translation>
    </message>
    <message>
        <source>Money moved between two of your own accounts is a transfer, not spending, and is left out of the spending figures on every other screen.</source>
        <translation>כסף שעובר בין שני חשבונות שלכם הוא העברה ולא הוצאה, והוא אינו נכלל בנתוני ההוצאות בשאר המסכים.</translation>
    </message>
    <message>
        <source>Name</source>
        <translation>שם</translation>
    </message>
    <message>
        <source>Name this view</source>
        <translation>שם לתצוגה הזו</translation>
    </message>
    <message>
        <source>Needs your attention</source>
        <translation>דורש את תשומת לבכם</translation>
    </message>
    <message>
        <source>Net worth</source>
        <translation>שווי נקי</translation>
    </message>
    <message>
        <source>Never</source>
        <translation>אף פעם</translation>
    </message>
    <message>
        <source>New password</source>
        <translation>משפט סיסמה חדש</translation>
    </message>
    <message>
        <source>New password again</source>
        <translation>משפט סיסמה חדש שוב</translation>
    </message>
    <message>
        <source>Next</source>
        <translation>הבא</translation>
    </message>
    <message>
        <source>Next month</source>
        <translation>החודש הבא</translation>
    </message>
    <message>
        <source>No accounts yet. Add one, and import a statement into it.</source>
        <translation>עדיין אין חשבונות. הוסיפו אחד וייבאו אליו דף חשבון.</translation>
    </message>
    <message>
        <source>No accounts yet. Add one, or import a statement, and this fills in.</source>
        <translation>עדיין אין חשבונות. הוסיפו אחד או ייבאו דף חשבון, וזה יתמלא.</translation>
    </message>
    <message>
        <source>No category matches. Try another word.</source>
        <translation>אין קטגוריה מתאימה. נסו מילה אחרת.</translation>
    </message>
    <message>
        <source>No database chosen yet.</source>
        <translation>עדיין לא נבחר מסד נתונים.</translation>
    </message>
    <message>
        <source>No database open</source>
        <translation>אין מסד נתונים פתוח</translation>
    </message>
    <message>
        <source>No note</source>
        <translation>אין הערה</translation>
    </message>
    <message>
        <source>No tag matches. Create it, or try another word.</source>
        <translation>אין תווית מתאימה. צרו אותה, או נסו מילה אחרת.</translation>
    </message>
    <message>
        <source>No tags</source>
        <translation>אין תוויות</translation>
    </message>
    <message>
        <source>No tags yet. Type a word and create the first one.</source>
        <translation>עדיין אין תוויות. הקלידו מילה וצרו את הראשונה.</translation>
    </message>
    <message>
        <source>No transactions match these filters.</source>
        <translation>אין תנועות שמתאימות לסינון הזה.</translation>
    </message>
    <message>
        <source>Normal</source>
        <translation>רגיל</translation>
    </message>
    <message>
        <source>Not categorised</source>
        <translation>לא מסווג</translation>
    </message>
    <message>
        <source>Not from an import</source>
        <translation>לא מייבוא</translation>
    </message>
    <message>
        <source>Not yet checked against a statement</source>
        <translation>טרם הושווה מול דף חשבון</translation>
    </message>
    <message>
        <source>Note</source>
        <translation>הערה</translation>
    </message>
    <message>
        <source>Nothing here is an estimate. Every figure is the sum of rows you can open and read.</source>
        <translation>שום נתון כאן אינו הערכה. כל סכום הוא צירוף של שורות שאפשר לפתוח ולקרוא.</translation>
    </message>
    <message>
        <source>Nothing imported yet</source>
        <translation>עדיין לא יובא דבר</translation>
    </message>
    <message>
        <source>Nothing in this period. Try a wider range, or a different grouping.</source>
        <translation>אין דבר בתקופה הזו. נסו טווח רחב יותר, או קיבוץ אחר.</translation>
    </message>
    <message>
        <source>Nothing is dated in this month.</source>
        <translation>אין דבר שמתוארך לחודש הזה.</translation>
    </message>
    <message>
        <source>Nothing is due in the next two weeks.</source>
        <translation>אין דבר שצפוי בשבועיים הקרובים.</translation>
    </message>
    <message>
        <source>Nothing is selected.</source>
        <translation>לא נבחר דבר.</translation>
    </message>
    <message>
        <source>Nothing left to categorise automatically</source>
        <translation>אין עוד מה לסווג אוטומטית</translation>
    </message>
    <message>
        <source>Nothing needs attention</source>
        <translation>אין דבר שדורש טיפול</translation>
    </message>
    <message>
        <source>Nothing needs your attention.</source>
        <translation>אין דבר שדורש את תשומת לבכם.</translation>
    </message>
    <message>
        <source>Nothing parsed with these settings. The date format is the usual cause.</source>
        <translation>דבר לא נקרא עם ההגדרות האלה. תבנית התאריך היא הסיבה הרגילה.</translation>
    </message>
    <message>
        <source>Nothing to budget yet. A category appears here once you have spending in it.</source>
        <translation>אין עדיין מה לתקצב. קטגוריה מופיעה כאן ברגע שיש בה הוצאה.</translation>
    </message>
    <message>
        <source>Nothing was bought in this month.</source>
        <translation>לא נרכש דבר בחודש הזה.</translation>
    </message>
    <message>
        <source>One signed amount column</source>
        <translation>עמודת סכום אחת עם סימן</translation>
    </message>
    <message>
        <source>Open without asking on this computer</source>
        <translation>פתיחה בלי לשאול במחשב הזה</translation>
    </message>
    <message>
        <source>Opening balance</source>
        <translation>יתרת פתיחה</translation>
    </message>
    <message>
        <source>Other</source>
        <translation>אחר</translation>
    </message>
    <message>
        <source>Over time</source>
        <translation>לאורך זמן</translation>
    </message>
    <message>
        <source>Over time samples the last day of each month, so a line that climbs in one step is telling you the month, not the day.</source>
        <translation>"לאורך זמן" דוגם את היום האחרון בכל חודש, ולכן קו שמטפס במדרגה אחת מצביע על החודש ולא על היום.</translation>
    </message>
    <message>
        <source>Overview</source>
        <translation>סקירה</translation>
    </message>
    <message>
        <source>Password</source>
        <translation>משפט סיסמה</translation>
    </message>
    <message>
        <source>Password again</source>
        <translation>משפט סיסמה שוב</translation>
    </message>
    <message>
        <source>Password changed. Your backups still use the old one.</source>
        <translation>משפט הסיסמה שונה. הגיבויים שלכם עדיין משתמשים בישן.</translation>
    </message>
    <message>
        <source>Pension</source>
        <translation>פנסיה</translation>
    </message>
    <message>
        <source>Period</source>
        <translation>תקופה</translation>
    </message>
    <message>
        <source>Point at the date, the merchant and the amount.</source>
        <translation>הצביעו על התאריך, בית העסק והסכום.</translation>
    </message>
    <message>
        <source>Previous month</source>
        <translation>החודש הקודם</translation>
    </message>
    <message>
        <source>Property</source>
        <translation>נכס</translation>
    </message>
    <message>
        <source>Purchased</source>
        <translation>נרכש</translation>
    </message>
    <message>
        <source>Put the rest here</source>
        <translation>שימו כאן את היתרה</translation>
    </message>
    <message>
        <source>Reading {}</source>
        <translation>קורא את {}</translation>
    </message>
    <message>
        <source>Reading {} row(s) like this.</source>
        <translation>קורא {} שורות כך.</translation>
    </message>
    <message>
        <source>Recovery key: {}</source>
        <translation>מפתח שחזור: {}</translation>
    </message>
    <message>
        <source>Remaining</source>
        <translation>נותר</translation>
    </message>
    <message>
        <source>Remove</source>
        <translation>הסרה</translation>
    </message>
    <message>
        <source>Remove the split</source>
        <translation>הסרת הפיצול</translation>
    </message>
    <message>
        <source>Remove this part</source>
        <translation>הסרת החלק הזה</translation>
    </message>
    <message>
        <source>Report</source>
        <translation>דוח</translation>
    </message>
    <message>
        <source>Reports</source>
        <translation>דוחות</translation>
    </message>
    <message>
        <source>Restoring from a backup is not built yet.</source>
        <translation>שחזור מגיבוי עדיין לא נבנה.</translation>
    </message>
    <message>
        <source>Row</source>
        <translation>שורה</translation>
    </message>
    <message>
        <source>Rows carrying more than one tag are counted under each, so these lines come to more than the ledger.</source>
        <translation>שורות שנושאות יותר מתווית אחת נספרות תחת כל אחת, ולכן השורות האלה מסתכמות ביותר מהספר.</translation>
    </message>
    <message>
        <source>Saturday</source>
        <translation>שבת</translation>
    </message>
    <message>
        <source>Save the split</source>
        <translation>שמירת הפיצול</translation>
    </message>
    <message>
        <source>Save this as a reusable template</source>
        <translation>שמירה כתבנית לשימוש חוזר</translation>
    </message>
    <message>
        <source>Save view</source>
        <translation>שמירת תצוגה</translation>
    </message>
    <message>
        <source>Saved views</source>
        <translation>תצוגות שמורות</translation>
    </message>
    <message>
        <source>Savings</source>
        <translation>חיסכון</translation>
    </message>
    <message>
        <source>Search merchants and notes</source>
        <translation>חיפוש בבתי עסק ובהערות</translation>
    </message>
    <message>
        <source>Security</source>
        <translation>אבטחה</translation>
    </message>
    <message>
        <source>See the balance sheet</source>
        <translation>הצגת המאזן</translation>
    </message>
    <message>
        <source>Select a transaction to see where it came from.</source>
        <translation>בחרו תנועה כדי לראות מאין הגיעה.</translation>
    </message>
    <message>
        <source>Separate debit and credit columns</source>
        <translation>עמודות חובה וזכות נפרדות</translation>
    </message>
    <message>
        <source>Settings</source>
        <translation>הגדרות</translation>
    </message>
    <message>
        <source>Shorter than {least} characters. Nothing can recover this password - not us, not a reset link - so make it one you will not forget.</source>
        <translation>קצרה מ-{least} תווים. אין דרך לשחזר את הסיסמה הזו - לא אנחנו ולא קישור לאיפוס - לכן בחרו סיסמה שלא תשכחו.</translation>
    </message>
    <message>
        <source>Skip this step</source>
        <translation>דילוג על השלב הזה</translation>
    </message>
    <message>
        <source>Small</source>
        <translation>קטן</translation>
    </message>
    <message>
        <source>Sort the uncategorised transactions into categories</source>
        <translation>שיוך העסקאות שטרם סווגו לקטגוריות</translation>
    </message>
    <message>
        <source>Spending grouped the way you want to read it, over a period you choose.</source>
        <translation>ההוצאות מקובצות באופן שנוח לכם לקרוא, לאורך תקופה שתבחרו.</translation>
    </message>
    <message>
        <source>Spent</source>
        <translation>הוצא</translation>
    </message>
    <message>
        <source>Spent this month</source>
        <translation>סך ההוצאות החודש</translation>
    </message>
    <message>
        <source>Split a transaction</source>
        <translation>פיצול תנועה</translation>
    </message>
    <message>
        <source>Status</source>
        <translation>מצב</translation>
    </message>
    <message>
        <source>Step {} of {}</source>
        <translation>שלב {} מתוך {}</translation>
    </message>
    <message>
        <source>Still to assign</source>
        <translation>נותר להקצות</translation>
    </message>
    <message>
        <source>Sunday</source>
        <translation>יום ראשון</translation>
    </message>
    <message>
        <source>Table</source>
        <translation>טבלה</translation>
    </message>
    <message>
        <source>Tag</source>
        <translation>תווית</translation>
    </message>
    <message>
        <source>Tags</source>
        <translation>תוויות</translation>
    </message>
    <message>
        <source>Take me there</source>
        <translation>קחו אותי לשם</translation>
    </message>
    <message>
        <source>Text size</source>
        <translation>גודל טקסט</translation>
    </message>
    <message>
        <source>That folder is not a FinTrack database.</source>
        <translation>התיקייה הזו אינה מסד נתונים של FinTrack.</translation>
    </message>
    <message>
        <source>The backup could not be written.</source>
        <translation>לא ניתן היה לכתוב את הגיבוי.</translation>
    </message>
    <message>
        <source>The balance is computed from the rows, not stored. It can only be wrong if a statement is missing.</source>
        <translation>היתרה מחושבת מתוך השורות ואינה נשמרת. היא יכולה להיות שגויה רק אם חסר דף חשבון.</translation>
    </message>
    <message>
        <source>The bar fills as spending builds up, and the tick on it marks how far through the month you are. Full is not failure - it means the budget is spent.</source>
        <translation>הפס מתמלא ככל שההוצאות נצברות, והסימן עליו מראה כמה מהחודש כבר חלף. פס מלא אינו כישלון - הוא אומר שהתקציב נוצל.</translation>
    </message>
    <message>
        <source>The database could not be created.</source>
        <translation>לא ניתן היה ליצור את מסד הנתונים.</translation>
    </message>
    <message>
        <source>The export could not be written.</source>
        <translation>לא ניתן היה לכתוב את הייצוא.</translation>
    </message>
    <message>
        <source>The figures at the top are the month so far: what came in, what went out, and the difference between them.</source>
        <translation>הנתונים בראש המסך מתארים את החודש עד כה: מה נכנס, מה יצא, וההפרש ביניהם.</translation>
    </message>
    <message>
        <source>The file could not be imported.</source>
        <translation>לא ניתן היה לייבא את הקובץ.</translation>
    </message>
    <message>
        <source>The month</source>
        <translation>החודש</translation>
    </message>
    <message>
        <source>The month laid out day by day, so spending can be seen in its shape.</source>
        <translation>החודש פרוש יום אחר יום, כדי שאפשר יהיה לראות את צורת ההוצאות.</translation>
    </message>
    <message>
        <source>The monthly card debit appears on the day it leaves the current account, which is why one day a month is much larger than the rest.</source>
        <translation>חיוב הכרטיס החודשי מופיע ביום שבו הוא יורד מחשבון העובר ושב, ולכן יום אחד בחודש גדול בהרבה מכל השאר.</translation>
    </message>
    <message>
        <source>The password changed, so this computer no longer opens it without asking.</source>
        <translation>הסיסמה השתנתה, ולכן המחשב הזה כבר לא פותח את מסד הנתונים בלי לשאול.</translation>
    </message>
    <message>
        <source>The password will be asked for again next time.</source>
        <translation>בפעם הבאה תתבקשו להזין את הסיסמה שוב.</translation>
    </message>
    <message>
        <source>The remembered password no longer opens this database. Please type it.</source>
        <translation>הסיסמה השמורה כבר לא פותחת את מסד הנתונים הזה. אנא הקלידו אותה.</translation>
    </message>
    <message>
        <source>The report could not be written.</source>
        <translation>לא ניתן היה לכתוב את הדוח.</translation>
    </message>
    <message>
        <source>Theme</source>
        <translation>ערכת נושא</translation>
    </message>
    <message>
        <source>There are no others from this merchant to change.</source>
        <translation>אין אחרות מבית העסק הזה לשינוי.</translation>
    </message>
    <message>
        <source>There is no way to recover this password. Lose it and the data is gone - not by policy, but because nobody, including us, holds a copy of the key.</source>
        <translation>אין דרך לשחזר את משפט הסיסמה הזה. אם הוא יאבד, הנתונים אבדו - לא מתוך מדיניות, אלא מפני שאף אחד, כולל אנחנו, אינו מחזיק עותק של המפתח.</translation>
    </message>
    <message>
        <source>There is nothing in this period to chart.</source>
        <translation>אין דבר בתקופה הזו להציג בתרשים.</translation>
    </message>
    <message>
        <source>These transactions are from different merchants.</source>
        <translation>התנועות האלה הן מבתי עסק שונים.</translation>
    </message>
    <message>
        <source>Things worth knowing now, while there is still time to act on them.</source>
        <translation>דברים שכדאי לדעת עכשיו, כל עוד יש זמן לפעול בעניינם.</translation>
    </message>
    <message>
        <source>This adds everything in the file to the ledger you have open. It does not replace it, and rows that are already here will be here twice. Import anyway?</source>
        <translation>פעולה זו מוסיפה את כל מה שבקובץ לפנקס הפתוח. היא אינה מחליפה אותו, ושורות שכבר נמצאות כאן יופיעו פעמיים. לייבא בכל זאת?</translation>
    </message>
    <message>
        <source>This computer will open the database without asking.</source>
        <translation>המחשב הזה יפתח את מסד הנתונים בלי לשאול.</translation>
    </message>
    <message>
        <source>This exact file has been imported before. Every row will most likely come back as already imported.</source>
        <translation>הקובץ המדויק הזה כבר יובא בעבר. סביר שכל שורה תחזור כמיובאת כבר.</translation>
    </message>
    <message>
        <source>This merchant has not been recognised yet, so there is nothing to match.</source>
        <translation>בית העסק הזה עדיין לא זוהה, ולכן אין למה להתאים.</translation>
    </message>
    <message>
        <source>This month</source>
        <translation>החודש</translation>
    </message>
    <message>
        <source>This month by category</source>
        <translation>החודש הזה לפי קטגוריה</translation>
    </message>
    <message>
        <source>This week</source>
        <translation>השבוע</translation>
    </message>
    <message>
        <source>This writes your whole ledger as plain, unencrypted JSON. Anyone who opens the file can read every transaction in it. Write it anyway?</source>
        <translation>פעולה זו כותבת את כל הפנקס כ-JSON פשוט ולא מוצפן. כל מי שיפתח את הקובץ יוכל לקרוא כל תנועה שבו. לכתוב בכל זאת?</translation>
    </message>
    <message>
        <source>This year</source>
        <translation>השנה</translation>
    </message>
    <message>
        <source>Thursday</source>
        <translation>יום חמישי</translation>
    </message>
    <message>
        <source>To</source>
        <translation>עד</translation>
    </message>
    <message>
        <source>To set a budget, type an amount in the field at the end of a category's row. It is saved as you type, and a category appears here once you have spending in it.</source>
        <translation>כדי לקבוע תקציב, הקלידו סכום בשדה שבסוף שורת הקטגוריה. הסכום נשמר תוך כדי הקלדה, וקטגוריה מופיעה כאן ברגע שיש בה הוצאה.</translation>
    </message>
    <message>
        <source>Today</source>
        <translation>היום</translation>
    </message>
    <message>
        <source>Total</source>
        <translation>סך הכול</translation>
    </message>
    <message>
        <source>Transactions</source>
        <translation>תנועות</translation>
    </message>
    <message>
        <source>Transfers and savings are excluded, because moving your own money is not an expense.</source>
        <translation>העברות וחיסכון אינם נכללים, משום שהעברת כסף שלכם אינה הוצאה.</translation>
    </message>
    <message>
        <source>Tuesday</source>
        <translation>יום שלישי</translation>
    </message>
    <message>
        <source>Type the current password above, then tick this again.</source>
        <translation>הקלידו למעלה את הסיסמה הנוכחית, ואז סמנו שוב.</translation>
    </message>
    <message>
        <source>Typed in by hand</source>
        <translation>הוקלד ידנית</translation>
    </message>
    <message>
        <source>Uncategorised</source>
        <translation>לא מסווג</translation>
    </message>
    <message>
        <source>Uncategorised only</source>
        <translation>לא מסווגים בלבד</translation>
    </message>
    <message>
        <source>Undo</source>
        <translation>ביטול פעולה</translation>
    </message>
    <message>
        <source>Warn before writing an unencrypted export</source>
        <translation>אזהרה לפני כתיבת ייצוא לא מוצפן</translation>
    </message>
    <message>
        <source>Wednesday</source>
        <translation>יום רביעי</translation>
    </message>
    <message>
        <source>What is due this month</source>
        <translation>מה צפוי החודש</translation>
    </message>
    <message>
        <source>What is this?</source>
        <translation>מה זה?</translation>
    </message>
    <message>
        <source>What you bought this month</source>
        <translation>מה קנית החודש</translation>
    </message>
    <message>
        <source>What you meant to spend this month, beside what you have spent.</source>
        <translation>מה תכננתם להוציא החודש, לצד מה שהוצאתם בפועל.</translation>
    </message>
    <message>
        <source>What you owe</source>
        <translation>מה אתם חייבים</translation>
    </message>
    <message>
        <source>What you owe is normally positive. A card you have overpaid shows a negative amount there, because the card owes you rather than the other way round - and that raises your net worth instead of lowering it.</source>
        <translation>"מה אתם חייבים" הוא בדרך כלל סכום חיובי. כרטיס ששילמתם עליו ביתר יוצג שם כסכום שלילי, משום שהכרטיס חייב לכם ולא להפך - וכך השווי הנקי עולה במקום לרדת.</translation>
    </message>
    <message>
        <source>What you own</source>
        <translation>מה בבעלותכם</translation>
    </message>
    <message>
        <source>What you own, what you owe, and the difference between them on a single day.</source>
        <translation>מה בבעלותכם, מה אתם חייבים, וההפרש ביניהם ביום אחד.</translation>
    </message>
    <message>
        <source>When I bought it</source>
        <translation>לפי מועד הרכישה</translation>
    </message>
    <message>
        <source>When it leaves my account</source>
        <translation>לפי מועד החיוב</translation>
    </message>
    <message>
        <source>When it was bought</source>
        <translation>מתי נרכש</translation>
    </message>
    <message>
        <source>When it was charged</source>
        <translation>מתי חויב</translation>
    </message>
    <message>
        <source>Where this month stands, without opening anything else.</source>
        <translation>היכן עומד החודש הזה, בלי לפתוח שום דבר אחר.</translation>
    </message>
    <message>
        <source>Which account?</source>
        <translation>איזה חשבון?</translation>
    </message>
    <message>
        <source>Which date to show each item on</source>
        <translation>לפי איזה תאריך להציג כל פריט</translation>
    </message>
    <message>
        <source>Which side an account sits on is decided by the kind of account it is, never by today's balance. A current account that is overdrawn stays under What you own as a negative amount; it does not move across and become a debt.</source>
        <translation>הצד שבו מופיע חשבון נקבע לפי סוג החשבון, ולעולם לא לפי היתרה של היום. חשבון עובר ושב ביתרת חובה נשאר תחת "מה בבעלותכם" כסכום שלילי; הוא אינו עובר צד והופך לחוב.</translation>
    </message>
    <message>
        <source>Why</source>
        <translation>למה</translation>
    </message>
    <message>
        <source>Worth knowing</source>
        <translation>כדאי לדעת</translation>
    </message>
    <message>
        <source>Write this down and keep it somewhere safe. It opens the database without the password, and it will not be shown again.</source>
        <translation>רשמו את זה ושמרו במקום בטוח. זה פותח את מסד הנתונים בלי משפט הסיסמה, והוא לא יוצג שוב.</translation>
    </message>
    <message>
        <source>You are set up</source>
        <translation>הכול מוכן</translation>
    </message>
    <message>
        <source>Your recovery key</source>
        <translation>מפתח השחזור שלכם</translation>
    </message>
    <message>
        <source>a name for this template</source>
        <translation>שם לתבנית הזו</translation>
    </message>
    <message>
        <source>about this tag</source>
        <translation>על התווית הזו</translation>
    </message>
    <message>
        <source>account</source>
        <translation>חשבון</translation>
    </message>
    <message>
        <source>account for {}</source>
        <translation>חשבון עבור {}</translation>
    </message>
    <message>
        <source>also apply to the others</source>
        <translation>להחיל גם על האחרות</translation>
    </message>
    <message>
        <source>amount</source>
        <translation>סכום</translation>
    </message>
    <message>
        <source>amount of this part</source>
        <translation>הסכום של החלק הזה</translation>
    </message>
    <message>
        <source>as of {}</source>
        <translation>נכון ל־{}</translation>
    </message>
    <message>
        <source>assign to {}</source>
        <translation>הקצאה ל־{}</translation>
    </message>
    <message>
        <source>balance</source>
        <translation>יתרה</translation>
    </message>
    <message>
        <source>balances</source>
        <translation>מאוזן</translation>
    </message>
    <message>
        <source>budget</source>
        <translation>תקציב</translation>
    </message>
    <message>
        <source>budget for {}</source>
        <translation>תקציב עבור {}</translation>
    </message>
    <message>
        <source>budget mode</source>
        <translation>מצב תקציב</translation>
    </message>
    <message>
        <source>categories</source>
        <translation>קטגוריות</translation>
    </message>
    <message>
        <source>categorised by {}, {} percent confident</source>
        <translation>סווג על ידי {}, ברמת ודאות {} אחוז</translation>
    </message>
    <message>
        <source>category</source>
        <translation>קטגוריה</translation>
    </message>
    <message>
        <source>category for this part</source>
        <translation>קטגוריה לחלק הזה</translation>
    </message>
    <message>
        <source>change over this period</source>
        <translation>השינוי בתקופה הזו</translation>
    </message>
    <message>
        <source>choose columns</source>
        <translation>בחירת עמודות</translation>
    </message>
    <message>
        <source>closing balance from the statement</source>
        <translation>יתרת הסגירה מדף החשבון</translation>
    </message>
    <message>
        <source>column holding the {}</source>
        <translation>העמודה שמחזיקה את {}</translation>
    </message>
    <message>
        <source>column {}</source>
        <translation>עמודה {}</translation>
    </message>
    <message>
        <source>date range</source>
        <translation>טווח תאריכים</translation>
    </message>
    <message>
        <source>goes negative</source>
        <translation>יורד למינוס</translation>
    </message>
    <message>
        <source>how the dates in this file are written</source>
        <translation>איך כתובים התאריכים בקובץ הזה</translation>
    </message>
    <message>
        <source>how the parts are typed</source>
        <translation>איך מוקלדים החלקים</translation>
    </message>
    <message>
        <source>how the split stands</source>
        <translation>איך הפיצול עומד</translation>
    </message>
    <message>
        <source>how this file says money went out</source>
        <translation>איך הקובץ הזה מציין שכסף יצא</translation>
    </message>
    <message>
        <source>import progress</source>
        <translation>התקדמות הייבוא</translation>
    </message>
    <message>
        <source>largest amount</source>
        <translation>הסכום הגדול ביותר</translation>
    </message>
    <message>
        <source>name says otherwise</source>
        <translation>השם אומר אחרת</translation>
    </message>
    <message>
        <source>no amount</source>
        <translation>אין סכום</translation>
    </message>
    <message>
        <source>no budget</source>
        <translation>אין תקציב</translation>
    </message>
    <message>
        <source>no budget set</source>
        <translation>לא הוגדר תקציב</translation>
    </message>
    <message>
        <source>note on this part</source>
        <translation>הערה על החלק הזה</translation>
    </message>
    <message>
        <source>off by</source>
        <translation>סטייה של</translation>
    </message>
    <message>
        <source>one of the amounts is not a number</source>
        <translation>אחד הסכומים אינו מספר</translation>
    </message>
    <message>
        <source>password</source>
        <translation>משפט סיסמה</translation>
    </message>
    <message>
        <source>password again</source>
        <translation>משפט סיסמה שוב</translation>
    </message>
    <message>
        <source>percentage of this part</source>
        <translation>האחוז של החלק הזה</translation>
    </message>
    <message>
        <source>projected</source>
        <translation>חזוי</translation>
    </message>
    <message>
        <source>remove {}</source>
        <translation>הסרת {}</translation>
    </message>
    <message>
        <source>report</source>
        <translation>דוח</translation>
    </message>
    <message>
        <source>rows this import would add</source>
        <translation>השורות שהייבוא הזה יוסיף</translation>
    </message>
    <message>
        <source>saved views</source>
        <translation>תצוגות שמורות</translation>
    </message>
    <message>
        <source>screens</source>
        <translation>מסכים</translation>
    </message>
    <message>
        <source>search</source>
        <translation>חיפוש</translation>
    </message>
    <message>
        <source>show {} as a table</source>
        <translation>הצגת {} כטבלה</translation>
    </message>
    <message>
        <source>smallest amount</source>
        <translation>הסכום הקטן ביותר</translation>
    </message>
    <message>
        <source>tags</source>
        <translation>תוויות</translation>
    </message>
    <message>
        <source>template for {}</source>
        <translation>תבנית עבור {}</translation>
    </message>
    <message>
        <source>that is more than the whole</source>
        <translation>זה יותר מהשלם</translation>
    </message>
    <message>
        <source>that is not an amount</source>
        <translation>זה אינו סכום</translation>
    </message>
    <message>
        <source>that is not the current password</source>
        <translation>זה אינו משפט הסיסמה הנוכחי</translation>
    </message>
    <message>
        <source>the file as it is</source>
        <translation>הקובץ כפי שהוא</translation>
    </message>
    <message>
        <source>the first rows as this mapping reads them</source>
        <translation>השורות הראשונות כפי שהמיפוי הזה קורא אותן</translation>
    </message>
    <message>
        <source>the two new passwords are not the same</source>
        <translation>שני משפטי הסיסמה החדשים אינם זהים</translation>
    </message>
    <message>
        <source>this would explain it</source>
        <translation>זה היה מסביר את זה</translation>
    </message>
    <message>
        <source>transactions</source>
        <translation>תנועות</translation>
    </message>
    <message>
        <source>undo: {}</source>
        <translation>ביטול: {}</translation>
    </message>
    <message>
        <source>what is still unplaced</source>
        <translation>מה עדיין לא שובץ</translation>
    </message>
    <message>
        <source>what this percentage comes to</source>
        <translation>למה האחוז הזה מסתכם</translation>
    </message>
    <message>
        <source>which date</source>
        <translation>איזה תאריך</translation>
    </message>
    <message>
        <source>which row names the columns</source>
        <translation>איזו שורה נושאת את שמות העמודות</translation>
    </message>
    <message>
        <source>why there is no offer</source>
        <translation>למה אין הצעה</translation>
    </message>
    <message>
        <source>why was this chosen?</source>
        <translation>למה זה נבחר?</translation>
    </message>
    <message>
        <source>working</source>
        <translation>עובד</translation>
    </message>
    <message>
        <source>worth a look</source>
        <translation>שווה בדיקה</translation>
    </message>
    <message>
        <source>{amount} carried in</source>
        <translation>{amount} הועברו פנימה</translation>
    </message>
    <message>
        <source>{amount} left</source>
        <translation>נותרו {amount}</translation>
    </message>
    <message>
        <source>{amount} over</source>
        <translation>{amount} מעל</translation>
    </message>
    <message>
        <source>{filed} categorised</source>
        <translation>סווגו {filed}</translation>
    </message>
    <message>
        <source>{filed} categorised, {left} still need you</source>
        <translation>סווגו {filed}, נותרו {left} לטיפולך</translation>
    </message>
    <message>
        <source>{} accounts</source>
        <translation>{} חשבונות</translation>
    </message>
    <message>
        <source>{} characters or more is a good target. Longer beats cleverer.</source>
        <translation>{} תווים ומעלה הם יעד טוב. ארוך עדיף על מתוחכם.</translation>
    </message>
    <message>
        <source>{} selected {} {}</source>
        <translation>{} נבחרו {} {}</translation>
    </message>
    <message>
        <source>{} to {}</source>
        <translation>{} עד {}</translation>
    </message>
    <message>
        <source>{} transactions imported.</source>
        <translation>{} תנועות יובאו.</translation>
    </message>
    <message>
        <source>{} transaction{}</source>
        <translation>{} תנועה{}</translation>
    </message>
    <message>
        <source>{} was not imported: {}</source>
        <translation>{} לא יובא: {}</translation>
    </message>
    <message>
        <source>{} was read as {}, encoded {}</source>
        <translation>{} נקרא כ־{}, בקידוד {}</translation>
    </message>
    <message>
        <source>{}, as a table</source>
        <translation>{}, כטבלה</translation>
    </message>
    <message>
        <source>{}: {} of {}, {}</source>
        <translation>{}: {} מתוך {}, {}</translation>
    </message>
</context>
</TS>
