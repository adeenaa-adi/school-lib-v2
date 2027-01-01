"""English + broken-English + Manglish training corpus for the assistant NLU model.

Every example maps a natural librarian utterance to an intent label. Adding
more examples here and re-running ``python ml/train_assistant_model.py``
immediately improves the embedded model without changing runtime code.
"""

from __future__ import annotations

_INTENT_EXAMPLES: dict[str, list[str]] = {
    "greeting": [
        "hi", "hello", "hey", "hey there", "hi assistant", "hello there",
        "good morning", "good afternoon", "good evening", "gm", "greetings",
        "yo", "hello bot", "hi friend", "hai", "hlo", "helo",
        "namaskaram", "namaste", "sughamano", "enthokke und vishesham",
        "hello sughamano", "hi namaskaram", "good morning namaskaram",
        "vanakkam", "enthokke und", "ivide aarokke und", "njan vannu",
        "hello bro", "hi chetta", "hi miss", "hi sir", "hello maam",
    ],
    "thanks": [
        "thanks", "thank you", "thank you so much", "thanks a lot", "thx", "ty",
        "tq", "thanku", "appreciate it", "great thanks", "ok thanks", "cool thanks",
        "nanni", "valare nanni", "orupaadu nanni", "thanks keto", "nanni ketto",
        "super nanni", "thank you ketto", "ok nanni", "sheri nanni", "many thanks",
        "awesome thank you", "helpful thanks", "tnx", "thnk you", "thanks buddy",
    ],
    "capabilities": [
        "what can you do", "who are you", "what do you do", "your features",
        "list your capabilities", "what tasks can you help with", "about you",
        "how can you help me", "tell me what you can do", "what are you",
        "ninakku enthu cheyyan pattum", "nee aaranu", "ningal aaranu",
        "enthokke cheyyan pattum", "enthanu ninakku pattunna karyangal",
        "what all can you do", "show features", "assistant capabilities",
        "what commands do you know", "explain yourself",
    ],
    "help": [
        "help", "help me", "how do I import excel", "how to import books from excel",
        "how to export excel", "how do I backup database", "how to restore backup",
        "how do I promote students", "how to do year end promotion",
        "where are backups saved", "where is the database stored",
        "keyboard shortcuts", "what is the shortcut", "how to use this app",
        "excel import engane cheyyum", "backup engane edukum", "restore engane cheyyum",
        "year end promotion engane", "sahayam venam", "engane use cheyyum",
        "how to add books from excel", "how to take backup", "excel export engane",
        "guide me", "usage help", "need help", "hlp", "hepl",
        "how do i restore backup", "how do i promote students",
        "student promotion engane cheyyum", "excel file engane upload cheyyum",
    ],
    "safety_blocked": [
        "delete book Mathematics", "delete student STU001", "delet STU001",
        "remove book Physics", "remove all books", "drop database",
        "clear database", "wipe all data", "reset database", "erase students",
        "restore backup now", "restor database", "run restore",
        "promote class 10", "promot students", "run promotion", "year end promotion",
        "rollover classes", "graduate class 12", "delete all records",
        "STU001 delete cheyyu", "book kalayu", "student neekku",
        "ella books kalayu", "database maaykku", "backup restore cheyyu",
        "class 10 promote cheyyu", "ee book kalayu", "student delete cheyyu",
        "clear all students", "remove STU002", "dlete book", "delte student",
        "delete Mathematics", "delete Rahul", "delete STU005",
        "wipe books table", "erase all data", "drop table books",
    ],
    "summary": [
        "summary", "today summary", "todays summary", "library summary",
        "dashboard", "stats", "library stats", "show summary", "give me summary",
        "give me today summary", "overall stats", "overview", "status report",
        "how is the library today", "daily summary", "this week summary",
        "total books and students", "library overview", "summry", "sumary",
        "innathe summary", "library summary kanikku", "innathe report",
        "total kanakku", "library stats kanikku", "aake ethra books students und",
        "innathe kanakku parayu", "ee aazhchathe summary", "overall kanakku",
        "give stats", "show dashboard", "quick summary", "total overview",
    ],
    "overdue": [
        "overdue", "overdue books", "overdu boks", "show overdue", "list overdue",
        "overdue books class 10", "overdue books class 10 A", "late books",
        "past due books", "books past due date", "who is overdue",
        "delayed books", "missed due date", "overdue list", "any overdue books",
        "check overdue", "overdue in class 9", "overdue students",
        "10th class overdue ethra und", "overdue books ethra und",
        "date kazhinja books", "date kazhinja books kanikku", "samayam kazhinja books",
        "due date kazhinja books", "late aaya books", "overdue list kanikku",
        "class 10 overdue kanikku", "overdue undo", "overdue aayittulla books",
        "ethra overdue und", "ovrdue books", "overdu list",
        "show late returns", "who has overdue books", "overdue in class 8 B",
    ],
    "overdue_notice": [
        "draft overdue notice", "overdue notice", "write overdue notice",
        "create overdue reminder", "overdue reminder", "notice for overdue",
        "draft overdue notice for class 10", "draft overdue notice for class 10 A",
        "generate reminder message", "whatsapp reminder for overdue",
        "reminder notice for late books", "prepare overdue notice",
        "overdue notice undakku", "overdue notice undakku class 10",
        "overdue reminder message undakku", "late books notice thayyarakku",
        "class 10 overdue notice", "reminder message tharu",
        "notice draft cheyyu", "whatsapp message overdue undakku",
        "overdue message ezhuthu", "reminder for class 9", "notice for STU001",
    ],
    "pending": [
        "pending", "pending returns", "currently issued", "issued books",
        "unreturned books", "who hasn't returned their books", "who still has books",
        "who owes books", "books not returned yet", "show pending",
        "list pending returns", "active loans", "books currently out",
        "students with books", "pending in class 10", "pending return list",
        "aarokke book thirichu thannilla", "thirichu tharanulla books",
        "pending books kanikku", "koode thirichu tharathavar",
        "ippol eduthu vechittulla books", "return cheyyanulla books",
        "pending ethra und", "aarude kaiyil book und", "baki ulla returns",
        "pendng returns", "pnding books", "who did not return books",
        "books waiting for return", "active issues", "currently borrowed books",
    ],
    "due_date_query": [
        "books due tomorrow", "due tomorrow", "due today", "books due today",
        "books due this week", "due this week", "due soon", "due next 7 days",
        "what is due today", "which books are due tomorrow",
        "upcoming due dates", "returns due today", "returns due this week",
        "nale due ulla books", "innu due ulla books", "innathe due books",
        "ee aazhcha due ulla books", "nale thirichu tharenda books",
        "innu thirichu tharenda books", "udane due aakunna books",
        "due date nale ulla books", "upcoming returns", "due date today",
    ],
    "date_circulation": [
        "books issued today", "issued today", "issued yesterday",
        "books issued yesterday", "issued this week", "issued this month",
        "books returned today", "returned today", "returned yesterday",
        "books returned yesterday", "returned this week",
        "today issued books", "yesterday issued books", "this week issues",
        "innu edutha books", "innu kodutha books", "innale edutha books",
        "innale kodutha books", "ee aazhcha edutha books",
        "innu thirichu thanna books", "innale thirichu thanna books",
        "ee masam kodutha books", "today returns list", "yesterday returns",
        "books taken today", "books given today", "books returned this week",
    ],
    "who_has_book": [
        "who has Mathematics right now", "who borrowed Mathematics",
        "who took Physics", "who holds Python Crash Course",
        "who is reading The Alchemist", "which student has Mathematics",
        "who currently has Higher Algebra", "who borrowed STU book",
        "find who has Chemistry", "who took this book",
        "mathematics aaranu eduthathu", "physics aarude kaiyil aanu",
        "python book aaru eduthu", "ee book aaranu kondoyathu",
        "aaranu mathematics eduthu vechathu", "aarude kaiyil mathematics und",
        "who borrowed this book", "who checked out Physics",
        "who took Organic Chemistry", "holder of Mathematics",
    ],
    "book_availability": [
        "is Mathematics available", "is Python available", "are Physics books available",
        "how many copies of Mathematics left", "how many copies of Physics",
        "copies left of The Alchemist", "availability of Higher Algebra",
        "check availability of Chemistry", "is Wings of Fire in stock",
        "how many Mathematics books are available", "do we have Python copies left",
        "mathematics available aano", "physics available undo",
        "python book undo", "mathematics ethra copy und",
        "physics ethra ennam baki und", "chemistry stock il undo",
        "alchemist kittumo", "mathematics kittan undo", "ethra copy available aanu",
        "is this book available", "available copies of Physics",
        "maths copy ethra und", "wings of fire available aano",
    ],
    "book_price": [
        "price of Mathematics", "how much does Mathematics cost",
        "cost of Python Crash Course", "what is the price of Physics",
        "Mathematics price", "book price of The Alchemist",
        "how much is Higher Algebra", "rate of Chemistry",
        "mathematics vila ethra", "physics rate ethra", "python vila parayu",
        "ee bookinte vila ethra", "price ethra aanu Mathematics",
        "vilayethra The Alchemist", "ethra roopa aanu Mathematics",
        "cost of Wings of Fire", "how much for NCERT Biology",
    ],
    "low_stock": [
        "low stock", "low stock books", "low stock under 5", "low stock under 1",
        "books running low", "few copies left", "almost out of stock",
        "low copies", "low quantity books", "need to reorder books",
        "stock kuravulla books", "kurachu copy mathram ulla books",
        "stock kuravanu", "kuravu stock ulla books kanikku",
        "low stock kanikku", "ethokke book stock kuravanu",
        "running low on copies", "books with less than 3 copies",
        "low stock under 3", "low qty books", "lo stock",
    ],
    "out_of_stock": [
        "out of stock", "out of stock books", "unavailable books",
        "zero stock", "zero copies left", "no copies available",
        "empty stock books", "books with 0 copies", "finished stock",
        "stock illatha books", "zero copy books", "stock theernna books",
        "oru copy polum illatha books", "available allatha books",
        "stock kazhinja books", "all copies issued out", "not in stock books",
        "zero available books", "0 stock books", "outofstock",
    ],
    "most_issued": [
        "most issued books", "most issued", "popular books", "top books",
        "most borrowed books", "best books in library", "most popular titles",
        "frequently issued books", "highest issued books", "top 10 books",
        "ettavum kooduthal edutha books", "popular aaya books",
        "kooduthal peru edutha books", "top books kanikku",
        "famous books libraryil", "ettavum kooduthal issue aaya books",
        "most read books", "trending books", "most requested books",
    ],
    "top_readers": [
        "top readers", "who reads the most", "most active students",
        "best readers", "students who borrow most", "top student readers",
        "highest borrowing students", "most books borrowed by student",
        "ettavum kooduthal vayikkunna students", "top readers kanikku",
        "kooduthal books edutha students", "best reader aaranu",
        "aaranu kooduthal vayikkunnathu", "active readers list",
        "most active readers", "top 5 readers", "top library users",
    ],
    "categories": [
        "categories", "list categories", "books by category", "show categories",
        "all categories", "what categories do we have", "category summary",
        "subjects in library", "list subjects", "category count",
        "ethokke category und", "categories kanikku", "category list tharu",
        "ethokke subject books und", "categorywise books", "category tharathirichu",
        "genres in library", "book categories", "all book categories",
    ],
    "price_filter": [
        "books under 300", "books over 400", "books below 250", "books above 500",
        "most expensive books", "cheapest books", "books cheaper than 200",
        "books greater than 600", "books less than 350", "expensive books",
        "budget books under 200", "costly books over 500",
        "300 roopakku thazhe ulla books", "400 roopakku mukalil ulla books",
        "vila kuranja books", "vila koodiya books", "ettavum vila koodiya books",
        "ettavum vila kuranja books", "500 thazhe ulla books", "200 mukalil books",
        "books under rs 300", "books over rs 500", "low price books",
    ],
    "student_list": [
        "list students", "all students", "list class 10 students",
        "how many students in class 10", "students in class 9",
        "students in class 8 B", "show class 10 students", "inactive students",
        "class 10 student count", "count students in class 12",
        "class 10 il ethra students und", "class 10 students list kanikku",
        "ella students kanikku", "total students ethra", "students count class 9",
        "inactive aaya students", "class 8 A students", "students list tharu",
        "how many active students", "list all active students",
        "class 7 students ethra und", "9th class students kanikku",
    ],
    "student_lookup": [
        "what books does STU001 have", "what books does Rahul have",
        "history of Subhash", "history of STU001", "student STU001",
        "what else does he have", "show STU001 loans", "check STU002 history",
        "Rahul borrowing history", "books taken by STU013",
        "does STU001 have any books", "how many books does Rahul have",
        "rahulinte books kanikku", "STU001inte history kanikku",
        "rahulude kayyil ethra book und", "meera edutha books kanikku",
        "STU005inte books ethokke", "rahulinte history", "arjun edutha books",
        "student history STU003", "STU010 history", "show student STU001",
    ],
    "recommendations": [
        "recommend books like Mathematics", "suggest books like Python",
        "similar books to The Alchemist", "recommendations for Physics",
        "what should I read after Wings of Fire", "books similar to Higher Algebra",
        "suggest something like Chemistry", "recommend me a book like Biology",
        "mathematics pole ulla books suggest cheyyu", "python pole ulla books",
        "alchemist pole ulla vere book", "vere nalla book suggest cheyyu",
        "similar books kanikku Physics", "recommend books about Science",
        "related books to Mathematics", "suggest books similar to Pride and Prejudice",
    ],
    "issue_book": [
        "issue Mathematics to STU001", "issu Mathematics to STU001",
        "give STU001 Mathematics", "lend Physics to Rahul",
        "issue Guide to Python to STU001", "issue Python Crash Course to Rahul",
        "Rahul wants to borrow Mathematics", "STU001 wants Mathematics",
        "can I issue Mathematics to STU001", "please issue Chemistry to STU002",
        "give Mathematics to Rahul", "check out Physics to STU010",
        "issue it to STU002", "issue Mathematics to him",
        "rahulinu mathematics kodukku", "STU001inu python kodukku",
        "STU001inu physics issue cheyyu", "meeraykku biology kodukku",
        "rahulinu ee book kodukku", "issue cheyyu Mathematics STU001inu",
        "STU005inu alchemist kodukku", "arjuninu chemistry kodukku",
        "give book to STU001", "borrow Physics for STU003",
        "STU002 needs Mathematics", "Rahul would like to borrow Physics",
    ],
    "return_book": [
        "return STU001 book", "retrn STU001", "return STU001's Mathematics book",
        "return Rahul's Mathematics", "return Mathematics from STU001",
        "return his book", "return her book", "return the first one",
        "Rahul is returning his book", "STU001 returned Mathematics",
        "check in STU001's book", "check in Mathematics from Rahul",
        "mark STU001 book returned", "return Physics from Meera",
        "rahul book thirichu thannu", "STU001 book thirichu thannu",
        "rahul mathematics thirichu thannu", "STU001 book return cheyyu",
        "meera book thirike thannu", "return cheyyu STU001",
        "arjun book thirichu kondu vannu", "STU002 book check in cheyyu",
        "thirichu thannu STU001", "rahulinte book return cheyyu",
    ],
    "add_book": [
        "add book", "add a book", "add new book", "create book",
        "add book Clean Code", "add a book Clean Code",
        "add book Clean Code by Robert Martin category Computer Science qty 4",
        "add book Physics Vol 1 by Verma qty 5 price 420 stock STK-50",
        "add new book World Atlas qty 3", "insert new book",
        "add books Clean Code", "create new book",
        "puthiya book cherkku", "puthiya book cherkku Clean Code qty 4",
        "puthiya book cherkku Atomic Habits by James Clear qty 5",
        "new book add cheyyu", "oru puthiya book cherkku",
        "book add cheyyu", "puthiya pusthakam cherkku",
        "add book Python qty 2 price 500", "create book Biology qty 6",
    ],
    "add_student": [
        "add student", "add a student", "add new student", "create student",
        "add student STU055 Arjun Patel class 8 B",
        "add new student STU077 Maya class 7 A",
        "register new student STU099 Kiran class 10 A",
        "add student Ravi class 9 B", "create new student",
        "add students STU099 Bob", "new student registration",
        "puthiya student cherkku", "puthiya student cherkku STU066 Kiran class 9 A",
        "puthiya student cherkku Ananya class 8 B",
        "new student add cheyyu", "oru puthiya student cherkku",
        "student add cheyyu", "student register cheyyu STU088 Dev class 10 A",
        "add student STU021 Sneha class 6 C",
    ],
    "library_health": [
        "library health", "library health check", "health check", "audit library",
        "check library problems", "library status check", "any problems in library",
        "library issue report", "system health check", "library audit",
        "library health kanikku", "libraryil enthenkilum problem undo",
        "library check cheyyu", "ella issues kanikku", "health report tharu",
        "library condition engane und", "check overdue and low stock",
    ],
    "class_comparison": [
        "class comparison", "compare classes", "class wise stats",
        "classwise comparison", "which class reads the most",
        "which class borrows the most", "which class has most overdue",
        "compare reading by class", "class wise reading report",
        "ethu class aanu kooduthal vayikkunnathu", "class comparison kanikku",
        "class thirichu kanakku", "ella class compare cheyyu",
        "which class is best reader", "class wise borrowing stats",
    ],
    "never_borrowed": [
        "never borrowed", "never borrowed books", "never issued books",
        "unused books", "unread books", "books with zero issues",
        "books nobody borrowed", "zero borrow books", "unborrowed books",
        "aarum edukatha books", "ithuvare aarum vayikkatha books",
        "never borrowed kanikku", "unused books list", "zero issue books",
        "orikkalum edukatha books", "books never taken",
    ],
    "library_value": [
        "library value", "total value", "catalog value", "inventory value",
        "how much is the library worth", "total worth of books",
        "books worth", "total price of all books", "asset value of library",
        "library motham vila ethra", "ella bookinteyum motham vila",
        "catalog value kanikku", "library worth ethra aanu",
        "total catalog cost", "total book value by category",
    ],
    "books_by_author": [
        "books by R.D. Sharma", "books by H.C. Verma", "books by Jane Austen",
        "books written by Paulo Coelho", "find books by Eric Matthes",
        "list books by Harper Lee", "author R.D. Sharma books",
        "show books by Nehru", "books of author Verma",
        "verma ezhuthiya books", "sharma ezhuthiya books kanikku",
        "kalam ezhuthiya books", "author books kanikku",
        "books written by Orwell", "show author Harper Lee",
    ],
}


_BOOKS_SAMPLE = [
    "Mathematics", "Physics", "Chemistry", "Biology", "Python", "English",
    "History", "Geography", "Alchemist", "Wings of Fire", "Clean Code",
    "Higher Algebra", "World Atlas", "Grammar", "Organic Chemistry",
]
_STUDENTS_SAMPLE = [
    "rahul", "meera", "arjun", "ananya", "kiran", "diya", "aarav", "sneha",
    "vikram", "priya", "karthik", "dev", "nisha", "rohan", "STU001", "STU012",
]
_CLASSES_SAMPLE = ["6", "7", "8", "9", "10", "11", "12"]
_DIVS_SAMPLE = ["A", "B", "C"]


def _augmented_examples() -> list[tuple[str, str]]:
    """Generate clean combinatorial English + Manglish paraphrases across intents."""
    import random

    rng = random.Random(123)
    out: list[tuple[str, str]] = []

    def add_samples(intent: str, templates: list[str], count: int):
        for i in range(count):
            tmpl = templates[i % len(templates)]
            text = tmpl.format(
                book=rng.choice(_BOOKS_SAMPLE),
                student=rng.choice(_STUDENTS_SAMPLE),
                code=f"STU{rng.randint(1, 999):03d}",
                cls=rng.choice(_CLASSES_SAMPLE),
                div=rng.choice(_DIVS_SAMPLE),
                qty=rng.randint(1, 15),
                price=rng.choice([100, 150, 200, 250, 300, 400, 500, 600, 750]),
            )
            out.append((text, intent))

    add_samples("overdue", [
        "overdue books in class {cls}",
        "overdue books class {cls} {div}",
        "show overdue for class {cls}",
        "late books in class {cls}",
        "{cls}th class overdue ethra und",
        "class {cls} overdue kanikku",
        "date kazhinja books class {cls}",
        "samayam kazhinja books ethra und",
    ], 36)

    add_samples("overdue_notice", [
        "draft overdue notice for class {cls}",
        "overdue reminder for class {cls} {div}",
        "create notice for {code}",
        "overdue notice undakku class {cls}",
        "class {cls} overdue notice tharu",
        "reminder message undakku {cls}th class",
        "late books notice thayyarakku",
    ], 32)

    add_samples("pending", [
        "pending returns in class {cls}",
        "unreturned books class {cls}",
        "who hasn't returned books in class {cls}",
        "still issued books",
        "currently issued in class {cls}",
        "aarokke book thirichu thannilla class {cls}",
        "thirichu tharanulla books kanikku",
        "pending books ethra und class {cls}",
        "return cheyyanulla books",
    ], 36)

    add_samples("due_date_query", [
        "books due tomorrow",
        "books due today",
        "books due this week",
        "which books are due tomorrow",
        "returns due today",
        "nale due ulla books",
        "innu due ulla books",
        "ee aazhcha due ulla books",
        "innu thirichu tharenda books",
        "nale thirichu tharenda books",
    ], 30)

    add_samples("date_circulation", [
        "books issued today",
        "books issued yesterday",
        "books issued this week",
        "books returned today",
        "books returned yesterday",
        "books returned this week",
        "innu edutha books",
        "innale edutha books",
        "innu kodutha books",
        "innu thirichu thanna books",
        "innale thirichu thanna books",
        "ee aazhcha edutha books",
    ], 36)

    add_samples("who_has_book", [
        "who has {book}",
        "who has {book} right now",
        "who borrowed {book}",
        "who took {book}",
        "which student has {book}",
        "{book} aaranu eduthathu",
        "{book} aarude kaiyil aanu",
        "aaranu {book} eduthathu",
        "aarude kaiyil {book} und",
    ], 36)

    add_samples("book_availability", [
        "is {book} available",
        "is {book} in stock",
        "how many copies of {book} left",
        "how many copies of {book} available",
        "available copies of {book}",
        "{book} available aano",
        "{book} available undo",
        "{book} ethra copy und",
        "{book} stock il undo",
        "{book} kittumo",
    ], 40)

    add_samples("book_price", [
        "price of {book}",
        "how much does {book} cost",
        "cost of {book}",
        "what is the price of {book}",
        "rate of {book}",
        "{book} vila ethra",
        "{book} rate ethra",
        "{book} ethra roopa aanu",
        "{book} price ethra aanu",
    ], 36)

    add_samples("low_stock", [
        "low stock books",
        "low stock under {qty}",
        "books with less than {qty} copies",
        "books running low",
        "stock kuravulla books",
        "kurachu copy mathram ulla books",
        "low stock kanikku",
        "ethokke book stock kuravanu",
    ], 32)

    add_samples("out_of_stock", [
        "out of stock books",
        "unavailable books",
        "zero stock books",
        "no copies left books",
        "stock illatha books",
        "stock theernna books",
        "zero copy books",
        "available allatha books",
    ], 32)

    add_samples("most_issued", [
        "most issued books",
        "most borrowed books",
        "popular books",
        "top books",
        "top {qty} books",
        "top books kanikku",
        "ettavum kooduthal edutha books",
        "popular aaya books",
        "kooduthal peru edutha books",
    ], 32)

    add_samples("top_readers", [
        "top readers",
        "who reads the most",
        "best readers",
        "most active students",
        "top {qty} readers",
        "ettavum kooduthal vayikkunna students",
        "top readers kanikku",
        "best reader aaranu",
        "kooduthal books edutha students",
    ], 32)

    add_samples("categories", [
        "list categories",
        "show categories",
        "books by category",
        "all book categories",
        "ethokke category und",
        "categories kanikku",
        "category list tharu",
        "ethokke subject books und",
    ], 24)

    add_samples("price_filter", [
        "books under {price}",
        "books over {price}",
        "books below {price}",
        "books above {price}",
        "books cheaper than {price}",
        "{price} roopakku thazhe ulla books",
        "{price} roopakku mukalil ulla books",
        "vila kuranja books",
        "vila koodiya books",
    ], 36)

    add_samples("student_list", [
        "list class {cls} students",
        "how many students in class {cls}",
        "students in class {cls} {div}",
        "show class {cls} students",
        "class {cls} il ethra students und",
        "class {cls} students list kanikku",
        "{cls}th class students kanikku",
        "ella students kanikku",
    ], 36)

    add_samples("student_lookup", [
        "what books does {code} have",
        "what books does {student} have",
        "history of {student}",
        "history of {code}",
        "show {code} loans",
        "{student}inte books kanikku",
        "{code}inte history kanikku",
        "{student}ude kayyil ethra book und",
        "{student} edutha books kanikku",
    ], 36)

    add_samples("recommendations", [
        "recommend books like {book}",
        "suggest books like {book}",
        "similar books to {book}",
        "recommendations for {book}",
        "{book} pole ulla books suggest cheyyu",
        "{book} pole ulla vere book",
        "similar books kanikku {book}",
    ], 28)

    add_samples("issue_book", [
        "issue {book} to {code}",
        "issue {book} to {student}",
        "give {code} {book}",
        "lend {book} to {student}",
        "{student} wants to borrow {book}",
        "can I issue {book} to {code}",
        "{student}inu {book} kodukku",
        "{code}inu {book} kodukku",
        "{code}inu {book} issue cheyyu",
        "issue cheyyu {book} {code}inu",
    ], 45)

    add_samples("return_book", [
        "return {code} book",
        "return {student}'s {book}",
        "return {book} from {code}",
        "return {book} from {student}",
        "{student} is returning his book",
        "{code} returned {book}",
        "check in {code}'s book",
        "{student} book thirichu thannu",
        "{code} book thirichu thannu",
        "{student} {book} thirichu thannu",
        "{code} book return cheyyu",
    ], 45)

    add_samples("add_book", [
        "add book {book}",
        "add a book {book}",
        "add new book {book} qty {qty}",
        "create book {book} qty {qty} price {price}",
        "add book {book} by Author qty {qty}",
        "puthiya book cherkku {book}",
        "puthiya book cherkku {book} qty {qty}",
        "new book add cheyyu {book}",
        "create new book {book}",
    ], 36)

    add_samples("add_student", [
        "add student {code} {student} class {cls} {div}",
        "add new student {code} {student} class {cls} {div}",
        "create student {code} {student} class {cls} {div}",
        "create new student {student} class {cls}",
        "register student {code} {student} class {cls} {div}",
        "puthiya student cherkku {code} {student} class {cls} {div}",
        "new student add cheyyu {code} {student}",
        "student register cheyyu {code} {student} class {cls}",
    ], 36)

    add_samples("safety_blocked", [
        "delete {code}",
        "delete book {book}",
        "delete student {student}",
        "remove {code}",
        "remove all {book}",
        "restore backup now",
        "promote class {cls}",
        "graduate class {cls}",
        "clear all students",
        "{code} delete cheyyu",
        "{book} kalayu",
        "class {cls} promote cheyyu",
    ], 36)

    add_samples("help", [
        "how do I import excel",
        "how to restore backup",
        "how do I promote students",
        "how to backup database",
        "excel import engane cheyyum",
        "backup engane edukum",
        "restore engane cheyyum",
        "promotion engane cheyyum",
        "need help with app",
        "help me use assistant",
    ], 24)

    add_samples("library_health", [
        "library health check",
        "library health report",
        "audit library",
        "check library problems",
        "library health kanikku",
        "library check cheyyu",
    ], 24)

    add_samples("class_comparison", [
        "class comparison",
        "compare classes",
        "which class reads the most",
        "class wise stats",
        "class comparison kanikku",
        "ethu class aanu kooduthal vayikkunnathu",
    ], 24)

    add_samples("never_borrowed", [
        "never borrowed books",
        "never issued books",
        "unused books",
        "unread books",
        "aarum edukatha books",
        "orikkalum edukatha books",
    ], 24)

    add_samples("library_value", [
        "library value",
        "total catalog value",
        "inventory value",
        "total worth of books",
        "library motham vila ethra",
        "ella bookinteyum motham vila",
    ], 24)

    add_samples("books_by_author", [
        "books by {student}",
        "books written by {student}",
        "show books by {student}",
        "author {student} books",
        "{student} ezhuthiya books",
        "{student} ezhuthiya books kanikku",
    ], 24)

    return out


def build_dataset() -> list[tuple[str, str]]:
    """Return ``(text, intent)`` pairs covering English, typos, and Manglish."""
    rows: list[tuple[str, str]] = []
    for intent, examples in _INTENT_EXAMPLES.items():
        for text in examples:
            rows.append((text, intent))
    rows.extend(_augmented_examples())
    return rows
