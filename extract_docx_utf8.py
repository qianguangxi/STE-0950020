# -*- coding: utf-8 -*-
import sys
import io
import zipfile
import xml.etree.ElementTree as ET

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

docx_path = r'e:\A-工作\A-宠物项圈\PET_COLLAR_SELF_CHECK_SOFTWARE\项圈产测方案.docx'

try:
    with zipfile.ZipFile(docx_path, 'r') as zip_ref:
        with zip_ref.open('word/document.xml') as f:
            tree = ET.parse(f)
            root = tree.getroot()
            
            namespaces = {
                'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
                'a': 'http://schemas.openxmlformats.org/drawingml/2006/main',
            }
            
            print("=" * 80)
            print("【正文内容提取】")
            print("=" * 80)
            
            for para in root.findall('.//w:p', namespaces):
                text_content = []
                for text_elem in para.findall('.//w:t', namespaces):
                    if text_elem.text:
                        text_content.append(text_elem.text)
                if text_content:
                    print(''.join(text_content))
            
            print("\n" + "=" * 80)
            print("【表格内容提取】")
            print("=" * 80)
            
            tables = root.findall('.//w:tbl', namespaces)
            for t_idx, table in enumerate(tables):
                print(f"\n--- 表格 {t_idx+1} ---")
                rows = table.findall('.//w:tr', namespaces)
                for row in rows:
                    cells = row.findall('.//w:tc', namespaces)
                    cell_texts = []
                    for cell in cells:
                        cell_content = []
                        for text_elem in cell.findall('.//w:t', namespaces):
                            if text_elem.text:
                                cell_content.append(text_elem.text)
                        cell_texts.append(''.join(cell_content))
                    print(" | ".join(cell_texts))
            
            print("\nDone!")
except Exception as e:
    print(f"Error: {e}")
    import traceback
    traceback.print_exc()
