# -*- coding: utf-8 -*-
from docx import Document

doc = Document(r'e:\A-工作\A-宠物项圈\PET_COLLAR_SELF_CHECK_SOFTWARE\项圈产测方案.docx')

print('=' * 80)
print('【正文段落】')
print('=' * 80)
for i, para in enumerate(doc.paragraphs):
    if para.text.strip():
        print(f'[P{i}] {para.text}')

print()
print('=' * 80)
print('【表格内容】')
print('=' * 80)

for t_idx, table in enumerate(doc.tables):
    print(f'\n--- 表格 {t_idx+1} ---')
    for r_idx, row in enumerate(table.rows):
        cells = [cell.text.strip().replace('\n', ' / ') for cell in row.cells]
        print(' | '.join(cells))

print('\nDone!')
