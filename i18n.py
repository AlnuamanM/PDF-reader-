"""Interface language (English / Arabic).
Texts are written in English in the code. When Arabic is chosen, every widget is translated the moment it is
created (an application-wide event filter), so dialogs and menus need no extra code. Edit AR to improve wording."""
import re

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (QAbstractButton, QComboBox, QGroupBox, QLabel, QLineEdit, QMenu, QPlainTextEdit,
                               QTabBar, QTreeWidget, QWidget)

LANG = "en"

AR = {
    # ribbon tabs and groups
    "File": "ملف", "Home": "الرئيسية", "Edit": "تحرير", "Annotate": "تعليقات", "Pages": "الصفحات",
    "Measure": "القياس", "View": "عرض", "Open": "فتح", "Save": "حفظ", "Print": "طباعة", "Export": "تصدير",
    "Convert": "تحويل", "Info": "معلومات", "Close": "إغلاق", "Help": "مساعدة", "Undo": "تراجع", "Tools": "الأدوات",
    "Navigate": "التنقل", "Zoom": "التكبير", "Rotate view": "تدوير العرض", "Insert": "إدراج", "History": "السجل",
    "Text markup": "تعليم النص", "Draw": "رسم", "Comment": "تعليق", "Style": "النمط", "Organise": "تنظيم",
    "Rotate": "تدوير", "Order": "الترتيب", "Split / merge": "تقسيم / دمج", "Stamp settings": "إعدادات الختم",
    "Scale": "المقياس", "Count": "العدّ", "Results": "النتائج", "Revisions": "المراجعات", "Appearance": "المظهر",
    "Panels": "اللوحات", "Language": "اللغة", "Text": "النص", "Edit text": "تعديل النص", "Translate": "ترجمة",
    "Print & export": "طباعة وتصدير", "Large drawings": "المخططات الكبيرة", "Find": "بحث",
    # actions
    "Recent": "الأخيرة", "Home page": "الصفحة الرئيسية", "Save as…": "حفظ باسم…", "Save a copy…": "حفظ نسخة…",
    "Print…": "طباعة…", "Current page": "الصفحة الحالية", "What's on screen": "ما يظهر بالشاشة",
    "To scale": "بالمقياس", "Poster / tiles": "بوستر / أجزاء", "Pages per sheet": "صفحات بالورقة",
    "Print to PDF": "طباعة إلى PDF", "Compare drawings": "مقارنة المخططات", "To Word": "إلى Word",
    "To images": "إلى صور", "To text": "إلى نص", "Properties": "الخصائص", "About": "حول البرنامج",
    "Check for updates": "البحث عن تحديثات", "Shortcuts": "الاختصارات", "Translate to Arabic": "ترجمة للعربي",
    "Split": "تقسيم", "Merge files": "دمج ملفات", "Close file": "إغلاق الملف", "Exit": "خروج", "Redo": "إعادة",
    "Copy": "نسخ", "Add text": "إضافة نص", "Delete text": "حذف النص", "Redact": "تعتيم", "Add image": "إضافة صورة",
    "Highlight": "تظليل", "Underline": "تسطير", "Strike": "شطب", "Highlight + note": "تظليل + ملاحظة",
    "Delete pages": "حذف صفحات", "Blank page": "صفحة فارغة", "From PDF…": "من ملف PDF…", "Rotate L": "تدوير يسار",
    "Rotate R": "تدوير يمين", "Extract pages": "استخراج صفحات", "Move up": "تحريك للأعلى",
    "Move down": "تحريك للأسفل", "Signature / stamp": "توقيع / ختم", "Date stamp": "ختم التاريخ",
    "Set scale": "تحديد المقياس", "Export CSV": "تصدير CSV", "Snap to lines": "الالتقاط على الخطوط",
    "Zoom in": "تكبير", "Zoom out": "تصغير", "Fit width": "ملء العرض", "Fit page": "ملء الصفحة",
    "Actual size": "الحجم الفعلي", "Rotate view left": "تدوير العرض يسار", "Rotate view right": "تدوير العرض يمين",
    "Invert page colours": "عكس ألوان الصفحة", "Dark theme": "الوضع الداكن", "Full screen": "ملء الشاشة",
    "First": "الأولى", "Previous": "السابقة", "Next": "التالية", "Last": "الأخيرة", "Pages panel": "لوحة الصفحات",
    "Bookmarks": "الفهرس", "Layers": "الطبقات", "Changes": "التعديلات", "Markups": "التعليقات",
    "Select": "تحديد", "Hand": "تحريك", "Note": "ملاحظة", "Pen": "قلم", "Highlighter": "قلم تظليل", "Line": "خط",
    "Arrow": "سهم", "Rectangle": "مستطيل", "Ellipse": "دائرة", "Length": "الطول", "Area": "المساحة",
    "Calibrate": "معايرة", "Print area": "طباعة منطقة", "Images to PDF": "صور إلى PDF", "Table": "جدول",
    "Insert table": "إدراج جدول", "English": "English", "Arabic": "العربية",
    # menus, status, messages
    "(no recent files)": "(لا توجد ملفات)", "Select all text on this page": "تحديد كل نص الصفحة",
    "Find this text in the file": "البحث عن هذا النص بالملف", "Add text here": "إضافة نص هنا",
    "Add note here…": "إضافة ملاحظة هنا…", "Place signature / stamp…": "وضع توقيع / ختم…",
    "Open a PDF first.": "افتح ملف PDF أولاً.", "Saved.": "تم الحفظ.", "Copied.": "تم النسخ.",
    "Select some text first (drag over it).": "حدد نصاً أولاً (اسحب عليه).",
    "Select the text you want to change (drag over it, or double-click a word).":
        "حدد النص الذي تريد تغييره (اسحب عليه أو انقر مرتين على كلمة).",
    "Select the text to translate first.": "حدد النص المراد ترجمته أولاً.",
    "Click where the note should go.": "انقر مكان الملاحظة.", "Click where the text should start.": "انقر مكان بداية النص.",
    "Drag a rectangle around the part you want to print.": "اسحب مستطيلاً حول الجزء المراد طباعته.",
    "Draw with the mouse.": "ارسم بالماوس.", "Drag the page to move it.": "اسحب الصفحة لتحريكها.",
    "Keyboard shortcuts": "اختصارات لوحة المفاتيح", "Tools": "الأدوات",
    "Drag a box on the page where the table should go. Esc cancels.": "اسحب مربعاً على الصفحة مكان الجدول. Esc للإلغاء.",
    "Drag a box on the page where the table should go.": "اسحب مربعاً على الصفحة مكان الجدول.",
    "Click to stamp. Size/rotation: ribbon, or + - [ ] keys. Esc to finish.":
        "انقر للختم. الحجم/الدوران من الشريط أو بمفاتيح + - [ ]. Esc للإنهاء.",
    "Click on the page (or drag a box) where it should go. Esc cancels.": "انقر على الصفحة مكانه. Esc للإلغاء.",
    "Set the drawing scale first: Measure → Calibrate (or choose a ratio).": "حدد مقياس المخطط أولاً: القياس ← معايرة.",
    "Click on each item to count it. Choose what you count in the ribbon. Esc to stop.":
        "انقر على كل عنصر لعدّه. اختر نوع العنصر من الشريط. Esc للإيقاف.",
    "Click points along the line; double-click or Enter to finish. Shift = straight lines.":
        "انقر نقاط الخط، ونقرتين أو Enter للإنهاء. Shift = خطوط مستقيمة.",
    "Click the corners; double-click or Enter to finish. Shift = straight lines.":
        "انقر الزوايا، ونقرتين أو Enter للإنهاء. Shift = خطوط مستقيمة.",
    "Drag along something with a known length (a dimension line, for example).": "اسحب على شيء طوله معروف (مثل خط بُعد).",
    "Make a PDF from photos or scans: order them, choose how many per page": "إنشاء PDF من صور: رتبها واختر عددها بالصفحة",
    "Insert a table: write it, then drag a box on the page": "إدراج جدول: اكتبه ثم اسحب مربعاً على الصفحة",
    "Save PDF": "حفظ PDF", "A new version is available:": "يوجد إصدار جديد:", "you have": "لديك",
    "Update now": "حدّث الآن", "What's new": "ما الجديد", "⬆ Update available": "⬆ يوجد تحديث", "Click on any text to change it right there (or select text first)": "انقر على أي نص لتعديله مباشرة",
    "Click on the text you want to change. Esc to stop.": "انقر على النص الذي تريد تعديله. Esc للإيقاف.",
    "Click on the text you want to change.": "انقر على النص الذي تريد تعديله.", "New note": "ملاحظة جديدة",
    "Text box": "مربع نص", "Save (Ctrl+Enter)": "حفظ (Ctrl+Enter)", "Delete this note": "حذف الملاحظة",
    "Close without saving (Esc)": "إغلاق بدون حفظ (Esc)",
    "Picture": "صورة", "Insert a picture (photo, logo, drawing). Then move / resize it freely": "إدراج صورة ثم تحريكها وتغيير حجمها بحرية",
    "Count table": "جدول العدّ", "Size…": "الحجم…", "Turn left": "تدوير لليسار", "Turn right": "تدوير لليمين",
    "Mirror": "عكس", "To front": "للأمام", "Opacity": "الشفافية", "Edit table": "تعديل الجدول",
    "Quick tools": "أدوات سريعة", "Sign & stamp": "التوقيع والختم", "Line style": "نمط الخط", "Comments": "الملاحظات",
    "Start": "البداية", "End": "النهاية", "Fill": "تعبئة", "Apply to selected": "تطبيق على المحدد",
    "━━━  Solid": "━━━  متصل", "─ ─ ─  Dashed": "─ ─ ─  متقطع", "·······  Dotted": "·······  منقط",
    "─ · ─  Dash-dot": "─ · ─  شرطة ونقطة", "None": "بدون", "→ Open arrow": "→ سهم مفتوح", "▶ Closed arrow": "▶ سهم مغلق",
    "● Circle": "● دائرة", "■ Square": "■ مربع", "◆ Diamond": "◆ معين", "| Bar": "| خط", "/ Slash": "/ مائل",
    "Symbol": "الرمز", "Apply current style": "تطبيق النمط الحالي", "Insert": "إدراج",
    "Printer preferences…": "إعدادات الطابعة…", "Windows print window…": "نافذة طباعة Windows…",
    "Quick print (Windows)…": "طباعة سريعة (Windows)…", "Edit table ": "تعديل الجدول", "Insert table": "إدراج جدول",
    "+ Row": "+ صف", "− Row": "− صف", "+ Column": "+ عمود", "− Column": "− عمود", "Equal widths": "عرض متساوٍ",
    "Column widths: drag the borders between the column letters": "عرض الأعمدة: اسحب الحدود بين رؤوس الأعمدة",
    "Rotate by": "تدوير بزاوية", "Text": "النص",
    "Click where the picture goes, or drag a box for its size. Esc cancels.": "انقر مكان الصورة أو اسحب مربعاً لحجمها. Esc للإلغاء.",
    "Click the picture, table or markup first, then use this command again.": "انقر على الصورة أو الجدول أولاً ثم أعد الأمر.",
    "Select markups first: Select objects tool, then click them.": "حدد التعليقات أولاً بأداة تحديد العناصر.",
    "Nothing counted yet. Use Count, then click the items.": "لم يتم عدّ شيء بعد.",
    "Select objects": "تحديد العناصر", "Objects": "العناصر", "Delete selected": "حذف المحدد",
    "Size and position…": "الحجم والموقع…", "Delete the whole layer": "حذف الطبقة كاملة",
    "Edit text": "تعديل النص", "Select all objects": "تحديد كل العناصر", "✥ Move": "✥ تحريك", "✎ Edit": "✎ تعديل",
    "▣ All": "▣ الكل", "🗑 Delete": "🗑 حذف", "Turn left 90°": "تدوير يسار 90°", "Turn right 90°": "تدوير يمين 90°",
    "Select every object on this page (Ctrl+A)": "تحديد كل العناصر في الصفحة (Ctrl+A)",
    "Delete the selection (Delete key)": "حذف المحدد (زر Delete)",
    "More: layer, style, opacity, mirror, bring to front…": "المزيد: الطبقة، النمط، الشفافية، عكس، للأمام…",
    "Drag to move the selection (or drag the object itself; arrow keys nudge)": "اسحب لتحريك المحدد (أو اسحب العنصر نفسه؛ الأسهم للتحريك الدقيق)",
    "Type over this text right on the page (or double-click it)": "اكتب فوق النص مباشرة على الصفحة (أو انقر عليه مرتين)",
    "Edit the table cells": "تعديل خلايا الجدول", "Exact size in mm": "الحجم بالضبط بالملم", "Edit the note / text": "تعديل الملاحظة / النص",
    "Font, size, colour, direction… (show / hide the text bar)": "الخط، الحجم، اللون، الاتجاه… (إظهار / إخفاء شريط النص)",
    "Apply (Ctrl+Enter, or click anywhere outside the box)": "تطبيق (Ctrl+Enter أو انقر خارج المربع)",
    "Moved text is written again with a matching font.": "النص المنقول أعيدت كتابته بخط مطابق.",
    "Click an object to select it, or drag a box around several. Drag a selected object to move it. Ctrl+A selects everything. Delete removes.":
        "انقر على عنصر لتحديده، أو اسحب مربعاً حول عدة عناصر. اسحب العنصر المحدد لتحريكه. Ctrl+A يحدد الكل. Delete يحذف.",
    "line(s)": "خط", "picture(s)": "صورة", "table(s)": "جدول", "markup(s)": "تعليق", "text block(s)": "فقرة نص",
    "Layer:": "الطبقة:", "Selected:": "المحدد:", "drag to move, arrows to nudge, Delete removes": "اسحب للتحريك، الأسهم للتحريك الدقيق، Delete للحذف",
    "Some of the moved text was written again with a matching font.": "جزء من النص المنقول أعيدت كتابته بخط مطابق.",
    "Paste picture": "لصق صورة", "There is no picture on the clipboard.": "لا توجد صورة منسوخة.",
    "Put a copied picture on the page (screenshot, from Word, AutoCAD, a file…) – Ctrl+V": "ضع صورة منسوخة على الصفحة (لقطة شاشة، من Word أو AutoCAD أو ملف…) – Ctrl+V",
    "Fit page width": "بعرض الصفحة", "Fit whole page": "بحجم الصفحة كاملة", "Centre on page": "في منتصف الصفحة",
    "Copy picture": "نسخ الصورة", "Picture copied – Ctrl+V puts a copy on the page.": "تم نسخ الصورة – Ctrl+V يضع نسخة على الصفحة.",
    "Cover the selected text permanently. The letters under it are removed from the file.": "تغطية النص المحدد نهائياً. الحروف تحته تُحذف من الملف.",
    "■ Black": "■ أسود", "□ White": "□ أبيض", "Cover the selected text for good – in black or white": "تعتيم النص المحدد نهائياً – بالأسود أو الأبيض",
    "Revision cloud": "غيمة مراجعة", "Review stamp": "ختم مراجعة", "Reviewer name…": "اسم المراجع…",
    "Your name on review stamps:": "اسمك على أختام المراجعة:", "Review": "مراجعة",
    "Approved / revise / rejected – with today's date and your name": "معتمد / يعدَّل / مرفوض – مع تاريخ اليوم واسمك",
    "PDF to AutoCAD": "PDF إلى أوتوكاد", "Which pages?": "أي صفحات؟", "This page": "هذه الصفحة", "All pages": "كل الصفحات",
    "Lines, text and layers as an AutoCAD drawing (DXF), at real size when the page has a scale":
        "الخطوط والنصوص والطبقات كملف أوتوكاد (DXF)، بالأبعاد الحقيقية عند ضبط المقياس",
    "Export to Excel": "تصدير إلى Excel", "Measurements, counts and comments as an Excel workbook (quantities)":
        "القياسات والعدّ والملاحظات في ملف Excel (جدول كميات)",
    "Measurements, counts and comments as an Excel workbook": "القياسات والعدّ والملاحظات في ملف Excel",
    "There are no measurements, counts or comments to export.": "لا توجد قياسات أو عدّ أو ملاحظات لتصديرها.",
    "Could not export": "تعذّر التصدير", "Saved": "تم الحفظ", "lines": "خط", "texts": "نص", "fills": "تعبئة", "pictures": "صورة",
    "at real size (millimetres) using the page scale": "بالأبعاد الحقيقية (ملم) حسب مقياس الصفحة",
    "at paper size in millimetres – set the scale first (Measure tab) to get real sizes":
        "بأبعاد الورقة بالملم – اضبط المقياس أولاً (تبويب القياس) للحصول على الأبعاد الحقيقية",
    "Hide layer": "إخفاء الطبقة", "Nothing selected": "لا يوجد تحديد", "Back to text selection": "رجوع لتحديد النص",
    "Delete everything on the layer": "حذف كل محتوى الطبقة", "on all pages? (You can undo this.)": "في كل الصفحات؟ (يمكن التراجع)",
    "Delete layer…": "حذف الطبقة…", "Size and position": "الحجم والموقع", "From left": "من اليسار", "From top": "من الأعلى",
    "Height": "الارتفاع", "Keep proportions": "الحفاظ على النسب", "Apply": "تطبيق",
    "Click a layer in the list first.": "اختر طبقة من القائمة أولاً.",
    "Remove everything drawn on the selected layer, on all pages": "حذف كل ما رُسم على الطبقة المحددة في كل الصفحات",
    "Click a line or image to select it. Drag a box: left→right = fully inside, right→left = touching. Shift adds.":
        "انقر خطاً أو صورة لتحديده. اسحب مربعاً: يسار←يمين = داخل بالكامل، يمين←يسار = ما يلمسه. Shift للإضافة.",
    "Click a line or image to select it. Drag a box: left→right = fully inside, right→left = touching. Shift adds. Delete removes. Drag an image to move it, its corners to resize.":
        "انقر خطاً أو صورة لتحديده. اسحب مربعاً للتحديد. Delete للحذف. اسحب الصورة لتحريكها وزواياها لتغيير حجمها.", "Choose images": "اختر الصور", "Open PDF": "فتح PDF", "Shortcuts ": "الاختصارات", "Navigation": "التنقل", "Tools ": "الأدوات",
    # home page
    "Recent files": "الملفات الأخيرة", "  Open PDF…  ": "  فتح PDF…  ", "Search": "بحث", "Folders…": "المجلدات…",
    "Also search inside the files (slower)": "البحث داخل الملفات أيضاً (أبطأ)",
    "Search PDF files on this computer by name…": "ابحث عن ملفات PDF في هذا الحاسوب بالاسم…",
    "No recent files yet.\nOpen a PDF, drag one onto the window, or search above.":
        "لا توجد ملفات حديثة.\nافتح ملف PDF أو اسحبه إلى النافذة أو ابحث بالأعلى.",
    "Add a folder…": "إضافة مجلد…", "Show in folder": "إظهار في المجلد", "Remove from list": "إزالة من القائمة",
    "Choose a folder to search first.": "اختر مجلداً للبحث أولاً.", "No folders chosen": "لم يتم اختيار مجلدات",
    # panels
    "This file has no bookmarks.": "لا يحتوي هذا الملف على فهرس.",
    "This file has no layers.\n(CAD drawings exported with layers show them here.)":
        "لا يحتوي هذا الملف على طبقات.\n(مخططات CAD المصدرة بطبقات تظهر هنا.)",
    "Click a step to return to that state. A new change after going back replaces the later steps.":
        "انقر على خطوة للرجوع إليها. أي تعديل جديد بعد الرجوع يستبدل الخطوات اللاحقة.",
    "Add bookmark here": "إضافة فهرس هنا", "◀ Previous": "◀ السابق", "Next ▶": "التالي ▶",
    "Export CSV…": "تصدير CSV…", "Match case": "مطابقة الحالة", "Whole word": "كلمة كاملة",
    "Find a word or text in this file…": "ابحث عن كلمة أو نص في هذا الملف…", "Filter markups…": "تصفية التعليقات…",
    "Not found": "غير موجود", "Show all": "إظهار الكل", "Hide all": "إخفاء الكل", "Page": "الصفحة", "Type": "النوع",
    "Content": "المحتوى", "Delete": "حذف", "Undo ": "تراجع", "Find ": "بحث",
    # inline editor
    "✓ Done": "✓ تم", "Cancel": "إلغاء", "Size": "الحجم", "⠿ Move": "⠿ تحريك", "Enter = new line": "Enter = سطر جديد",
    "Direction: auto": "الاتجاه: تلقائي", "Right to left  ←": "من اليمين لليسار  ←",
    "Left to right  →": "من اليسار لليمين  →", "Digits as typed": "الأرقام كما كُتبت", "Digits 123": "أرقام 123",
    "Digits ١٢٣": "أرقام ١٢٣", "Text colour": "لون النص", "Align left": "محاذاة لليسار", "Centre": "توسيط",
    "Align right": "محاذاة لليمين", "Justify": "ضبط", "Drag to move the text": "اسحب لتحريك النص",
    "Drag to change the width": "اسحب لتغيير العرض",
    "Font (all fonts installed on this computer)": "الخط (كل الخطوط المثبتة في الحاسوب)",
    # ribbon widgets
    "Colour": "اللون", "Width": "العرض", "Scale: not set": "المقياس: غير محدد", "Show results in": "عرض النتائج بـ",
    "Count what": "عدّ ماذا", "Keep stamping (Esc to stop)": "ختم متكرر (Esc للإيقاف)", "Rotation": "الدوران",
    "Random": "عشوائي", "Item": "عنصر", "Door": "باب", "Window": "شباك", "Column": "عمود", "Light": "إنارة",
    "Socket": "مقبس", "Sprinkler": "مرشة", "AC unit": "مكيف",
    # dialogs (general)
    "OK": "موافق", "Yes": "نعم", "No": "لا", "Discard": "تجاهل", "Browse…": "استعراض…", "Remove": "إزالة",
    "Add files…": "إضافة ملفات…", "Bold": "عريض", "Italic": "مائل", "Clear": "مسح", "Ink": "الحبر",
    "Split PDF": "تقسيم PDF", "Merge PDF files": "دمج ملفات PDF", "Merge": "دمج",
    "Files are joined in this order (drag to reorder):": "تُدمج الملفات بهذا الترتيب (اسحب لتغييره):",
    "By page ranges – each range becomes a file": "حسب نطاقات الصفحات – كل نطاق ملف",
    "Every N pages": "كل N صفحة", "Each page as a separate file": "كل صفحة ملف منفصل",
    "By top-level bookmarks": "حسب الفهرس الرئيسي", "Ranges": "النطاقات", "Save in": "الحفظ في",
    "Export pages as images": "تصدير الصفحات كصور", "Resolution (dpi)": "الدقة (dpi)", "Format": "الصيغة",
    "Draw your signature": "ارسم توقيعك", "Sign with the mouse, pen or finger:": "وقّع بالماوس أو القلم أو الإصبع:",
    "Save signature": "حفظ التوقيع", "New text stamp": "ختم نصي جديد", "Save stamp": "حفظ الختم",
    "Add today's date": "إضافة تاريخ اليوم", "Frame": "إطار", "Optional second line, e.g. name / company":
        "سطر ثانٍ اختياري، مثل الاسم / الشركة",
    "Signatures & stamps": "التواقيع والأختام",
    "Choose one, then click on the page where it should go.": "اختر واحداً ثم انقر مكانه على الصفحة.",
    "Draw signature…": "رسم توقيع…", "Import image…": "استيراد صورة…", "New text stamp…": "ختم نصي جديد…",
    "New round stamp…": "ختم دائري جديد…", "Place on page": "وضع على الصفحة",
    "Make the white background transparent?": "جعل الخلفية البيضاء شفافة؟",
    "New round stamp": "ختم دائري جديد", "Top text": "النص العلوي", "Middle": "الوسط", "Bottom text": "النص السفلي",
    "Add today's date in the middle": "إضافة تاريخ اليوم بالوسط", "Double ring": "حلقة مزدوجة",
    "Stars between top and bottom": "نجوم بين الأعلى والأسفل",
    "Calibrate scale": "معايرة المقياس", "Real length": "الطول الحقيقي", "Use for all pages": "لكل الصفحات",
    "Drawing scale": "مقياس المخطط", "The drawing is printed at the scale:": "المخطط مطبوع بمقياس:",
    "Tip: if the sheet was scaled when it was plotted, use Calibrate instead.":
        "ملاحظة: إذا تغير حجم اللوحة عند الطباعة استخدم المعايرة.",
    "Document properties": "خصائص المستند", "Title": "العنوان", "Author": "المؤلف", "Subject": "الموضوع",
    "Creator": "المنشئ", "Producer": "المنتج", "Created": "تاريخ الإنشاء", "Modified": "تاريخ التعديل",
    "PDF version": "إصدار PDF", "Page size": "حجم الصفحة",
    "English → Arabic": "إنكليزي ← عربي", "Arabic → English": "عربي ← إنكليزي", "Translate:": "ترجمة:",
    "Original": "الأصل", "Translation": "الترجمة", "Copy translation": "نسخ الترجمة",
    "Replace text in file": "استبدال النص في الملف", "Add as note": "إضافة كملاحظة", "Translating…": "جارٍ الترجمة…",
    "Google API key…": "مفتاح Google API…",
    "Images to PDF ": "صور إلى PDF", "Drag to change the order. Double-click to rotate.":
        "اسحب لتغيير الترتيب. انقر مرتين للتدوير.",
    "Add images…": "إضافة صور…", "Rotate ↻": "تدوير ↻", "Sort by name": "ترتيب بالاسم",
    "Orientation": "الاتجاه", "Automatic": "تلقائي", "Portrait": "عمودي", "Landscape": "أفقي", "Layout": "التخطيط",
    "Images": "الصور", "Fit (keep proportions)": "ملاءمة (حفظ النسب)", "Fill the cell (stretch)": "ملء الخانة (تمطيط)",
    "Margins": "الهوامش", "Gap": "المسافة", "Write the file name under each image": "كتابة اسم الملف تحت كل صورة",
    "Create PDF…": "إنشاء PDF…", "Add as pages to the open file": "إضافة كصفحات للملف المفتوح",
    "Same as image": "نفس حجم الصورة", "Add images": "أضف صوراً", "1 per page": "1 بالصفحة",
    "Rows": "الصفوف", "Columns": "الأعمدة", "First row is a header": "الصف الأول عناوين",
    "Right to left (Arabic)": "من اليمين لليسار (عربي)", "Text size": "حجم النص", "Lines": "الخطوط",
    "Line width": "سمك الخط", "Header colour": "لون العناوين", "Text: centre": "النص: وسط", "Text: start": "النص: بداية",
    "Tip: paste cells copied from Excel with Ctrl+V. After OK, drag a box on the page.":
        "ملاحظة: الصق خلايا من Excel بـ Ctrl+V. بعد الموافقة اسحب مربعاً على الصفحة.",
    # print center
    "Printer": "الطابعة", "Printer properties…": "خصائص الطابعة…", "Copies": "النسخ", "Collate": "ترتيب النسخ",
    "Sides": "الوجه", "One side": "وجه واحد", "Both sides – long edge": "الوجهين – الحافة الطويلة",
    "Both sides – short edge": "الوجهين – الحافة القصيرة", "Black & white": "أبيض وأسود",
    "All pages": "كل الصفحات", "Pages…": "صفحات…", "What is on screen now": "ما يظهر بالشاشة الآن",
    "Selected area": "المنطقة المحددة", "All in range": "كل النطاق", "Odd pages only": "الفردية فقط",
    "Even pages only": "الزوجية فقط", "Reverse order": "ترتيب معكوس", "Paper": "الورق",
    "Same as the PDF page": "نفس حجم صفحة PDF", "Size and scale": "الحجم والمقياس", "Fit to paper": "ملاءمة الورقة",
    "Shrink large pages only": "تصغير الصفحات الكبيرة فقط", "Actual size (100 %)": "الحجم الفعلي (100 %)",
    "Custom": "مخصص", "To drawing scale": "بمقياس المخطط", "Centre on the paper": "توسيط على الورقة",
    "Poster: split large drawings over several sheets": "بوستر: تقسيم المخطط الكبير على عدة أوراق",
    "Glue / cut lines": "خطوط اللصق / القص", "1 page per sheet": "صفحة واحدة بالورقة",
    "Content and quality": "المحتوى والجودة", "Print markups, comments and measurements": "طباعة التعليقات والقياسات",
    "Quality": "الجودة", "Draft (150 dpi)": "مسودة (150 dpi)", "Normal (300 dpi)": "عادية (300 dpi)",
    "High (600 dpi)": "عالية (600 dpi)", "Plot stamp: file name, page, scale, date": "ختم الطباعة: الملف، الصفحة، المقياس، التاريخ",
    "Watermark": "علامة مائية", "Save as PDF…": "حفظ كـ PDF…", "  Print  ": "  طباعة  ", "Colour ": "ملون",
    "Nothing to print": "لا يوجد ما يُطبع",
    # compare / update / misc
    "Old version:": "النسخة القديمة:", "Compare": "مقارنة", "Overlay": "تراكب", "New only": "الجديد فقط",
    "Old only": "القديم فقط", "Show": "عرض", "Fit": "ملاءمة", "Save image…": "حفظ صورة…",
    "Update available": "يوجد تحديث", "Update now": "حدّث الآن", "Later": "لاحقاً", "Skip this version": "تخطي هذا الإصدار",
    "What's new:": "الجديد:", "Check for updates automatically when the program starts":
        "البحث عن تحديثات تلقائياً عند تشغيل البرنامج",
}

# texts that contain numbers or names: (pattern, Arabic template)
PATTERNS = [
    (re.compile(r"^Sheet (\d+) of (\d+)$"), r"الورقة \1 من \2"),
    (re.compile(r"^(\d+) per page$"), r"\1 بالصفحة"),
    (re.compile(r"^(\d+) pages per sheet$"), r"\1 صفحات بالورقة"),
    (re.compile(r"^Current page \((\d+)\)$"), r"الصفحة الحالية (\1)"),
    (re.compile(r"^(\d+) results?$"), r"\1 نتيجة"),
    (re.compile(r"^Scale: (.*)$"), r"المقياس: \1"),
    (re.compile(r"^You have the latest version \((.*)\)\.$"), r"لديك آخر إصدار (\1)."),
]


def tr(text):
    if LANG != "ar" or not text:
        return text
    t = AR.get(text)
    if t is not None:
        return t
    core = text.rstrip(":…").strip()
    if core != text and core in AR:
        return AR[core] + text[len(text.rstrip(":…")):]
    for pat, rep in PATTERNS:
        if pat.match(text):
            return pat.sub(rep, text)
    return text


class _Translator(QObject):
    """Translates widgets as they are created."""

    def eventFilter(self, obj, e):
        et = e.type()
        if et == QEvent.Polish and isinstance(obj, QWidget):
            translate_widget(obj)
        elif et == QEvent.Show and isinstance(obj, QMenu):
            for a in obj.actions():
                if a.text():
                    a.setText(tr(a.text()))
        return False


def translate_widget(w):
    if w.property("_tr"):
        return
    w.setProperty("_tr", True)
    from PySide6.QtWidgets import QDockWidget
    if (w.isWindow() or isinstance(w, QDockWidget)) and w.windowTitle():
        w.setWindowTitle(tr(w.windowTitle()))
    if w.toolTip():
        w.setToolTip(tr(w.toolTip()))
    if isinstance(w, QLabel):
        if w.text() and not w.text().startswith("<"):
            w.setText(tr(w.text()))
    elif isinstance(w, QAbstractButton):
        if w.text():
            w.setText(tr(w.text()))
    elif isinstance(w, QGroupBox):
        w.setTitle(tr(w.title()))
    elif isinstance(w, QLineEdit) or isinstance(w, QPlainTextEdit):
        if w.placeholderText():
            w.setPlaceholderText(tr(w.placeholderText()))
    elif isinstance(w, QComboBox) and not w.isEditable():
        for i in range(w.count()):
            w.setItemText(i, tr(w.itemText(i)))
    elif isinstance(w, QTabBar):
        for i in range(w.count()):
            w.setTabText(i, tr(w.tabText(i)))
    elif isinstance(w, QTreeWidget):
        h = w.headerItem()
        for i in range(h.columnCount()):
            h.setText(i, tr(h.text(i)))


_filter = None


def install(app, lang):
    """Call once, before any window is created."""
    global LANG, _filter
    LANG = "ar" if lang == "ar" else "en"
    if LANG == "ar":
        app.setLayoutDirection(Qt.RightToLeft)
        _filter = _Translator()
        app.installEventFilter(_filter)
        from PySide6.QtWidgets import QStatusBar
        orig = QStatusBar.showMessage
        QStatusBar.showMessage = lambda self, text, timeout=0: orig(self, tr(text), timeout)
