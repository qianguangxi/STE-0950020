
# -*- coding: utf-8 -*-
import sys

try:
    from docx import Document
except ImportError:
    print("ERROR: python-docx not installed. Trying to install...")
    import subprocess
    subprocess.call([sys.executable, "-m", "pip", "install", "python-docx"])
    from docx import Document

doc = Document(r'E:\A-工作\A-宠物项圈\PET_COLLAR_SELF_CHECK_SOFTWARE\RD062025001-0004 EGW-0BAA-CN 基站串口通讯协议 A5.docx')

with open(r'E:\A-工作\A-宠物项圈\PET_COLLAR_SELF_CHECK_SOFTWARE\docx_output.txt', 'w', encoding='utf-8') as f:

    f.write("=" * 80 + "\n")
    f.write("【正文段落】\n")
    f.write("=" * 80 + "\n")
    for i, para in enumerate(doc.paragraphs):
        if para.text.strip():
            f.write(f"[P{i}] {para.text}\n")

    f.write("\n")
    f.write("=" * 80 + "\n")
    f.write("【表格内容】\n")
    f.write("=" * 80 + "\n")

    for t_idx, table in enumerate(doc.tables):
        f.write(f"\n--- 表格 {t_idx+1} ---\n")
        for r_idx, row in enumerate(table.rows):
            cells = [cell.text.strip().replace('\n', ' / ') for cell in row.cells]
            f.write(" | ".join(cells) + "\n")

print("Done! Output written to docx_output.txt")
