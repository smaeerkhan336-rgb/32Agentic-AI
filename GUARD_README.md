# AI सुरक्षा गार्ड (login / token / server)

## दो परतें
1. guard.py  → हर रिक्वेस्ट पर, मिलीसेकंड में, पक्के नियम से ब्लॉक (बिना AI)
2. guard_ai.py → पीछे से लॉग पढ़कर login_guard / token_guard / server_guard से फ़ैसला, सिर्फ़ तय एक्शन

## ऐप में जोड़ना (Flask)
    import guard
    guard.flask_hook(app)                      # हर रिक्वेस्ट जाँच + 404 स्कैन पकड़ना

लॉगिन व्यू में:
    ok = check_password(...)
    guard.record("login_ok" if ok else "login_fail", ip, user=username)

टोकन जाँच में:
    fp = guard.fingerprint(token)
    guard.record("token_invalid", ip, detail=f"fp={fp}")     # गलत टोकन पर
    guard.record("token_ip_change", ip, detail=f"fp={fp}")   # टोकन नए IP से दिखे तो

चलाना:  python guard_ai.py     (अलग टर्मिनल/सर्वर पर)

## अलग-अलग सर्वर पर लगाना
हर सर्वर पर अपना guard.py + guard.db चलाएँ। AI वाला guard_ai.py किसी भी एक मज़बूत मशीन पर चल सकता है;
उसे दूसरे सर्वर की guard.db पढ़नी हो तो GUARD_DB से रास्ता दें (नेटवर्क ड्राइव/rsync)। असली इंटरनेट-फेसिंग ब्लॉक के लिए
Nginx/Cloudflare/ufw में भी वही IP डालना सबसे मज़बूत रहता है।

## सुरक्षा के नियम (जानबूझकर रखे)
- GUARD_DRY_RUN=1 डिफ़ॉल्ट: पहले 1-2 हफ़्ते सिर्फ़ अलर्ट देखें, फिर GUARD_DRY_RUN=0
- GUARD_ALLOW में अपना IP डालें (वरना खुद ब्लॉक हो सकते हैं)
- कोई ब्लॉक 24 घंटे से लंबा नहीं; AI केवल 0.8+ भरोसे पर एक्शन लेता है, बाकी पर अलर्ट
- इवेंट का टेक्स्ट AI को "डेटा" की तरह दिया जाता है, निर्देश नहीं (prompt-injection से बचाव)
- असली टोकन कभी सेव नहीं होता, सिर्फ़ उसका fingerprint
- अलर्ट देखें: sqlite3 guard.db "select * from alerts order by id desc limit 20"
- गलती से ब्लॉक हुआ: python -c "import guard;guard.unblock('1.2.3.4')"
