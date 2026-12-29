import io
import zipfile
from pathlib import Path

def extract_document(name, data):
    if not data or len(data)>5_000_000:raise ValueError("Datei muss zwischen 1 Byte und 5 MB groß sein.")
    ext=Path(name).suffix.lower()
    if ext==".txt":
        text=data.decode("utf-8-sig")
    elif ext==".pdf":
        from pypdf import PdfReader
        pdf=PdfReader(io.BytesIO(data))
        if pdf.is_encrypted or len(pdf.pages)>50:raise ValueError("Nur unverschlüsselte PDFs bis 50 Seiten.")
        text="\n".join(p.extract_text() or "" for p in pdf.pages)
    elif ext==".docx":
        from docx import Document
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(i.file_size for i in archive.infolist())>20_000_000:raise ValueError("DOCX zu groß.")
        doc=Document(io.BytesIO(data))
        text="\n".join(p.text for p in doc.paragraphs)
    else: raise ValueError("Nur TXT, PDF und DOCX werden unterstützt.")
    text=text.strip()
    if not text or len(text)>50_000:raise ValueError("Kein Text erkannt oder über 50.000 Zeichen.")
    return text
