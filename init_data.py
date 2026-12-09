import os
from Backend.db import init_db

os.makedirs("Backend/Data/Output", exist_ok=True)

init_db()

faq_path = "Backend/Data/FAQ_Questions.txt"
if not os.path.exists(faq_path):
    with open(faq_path, "w", encoding="utf-8") as f:
        f.write("Q: Are your cosmetic products cruelty-free?\nA: Yes, 100% cruelty-free.\n")

open("Backend/Data/History.txt", "a", encoding="utf-8").close()
print("Data files initialized successfully!")