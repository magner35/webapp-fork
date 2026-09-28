import sys, os
from pypdf import PdfWriter
from PIL import Image

out = sys.argv[1]
writer = PdfWriter()

def append_pdf(path):
    # some source PDFs are malformed (duplicate /Info etc.) - repair with pikepdf and retry
    try:
        writer.append(path)
    except Exception as e:
        print('WARN repairing broken pdf: ' + path + ' (' + str(e) + ')')
        import pikepdf, tempfile
        fd, tmp = tempfile.mkstemp(suffix='.pdf')
        os.close(fd)
        with pikepdf.open(path) as pdf:
            pdf.save(tmp)
        writer.append(tmp)
        os.remove(tmp)

for path in sys.argv[2:]:
    ext = os.path.splitext(path)[1].lower()
    if ext in ('.jpg', '.jpeg', '.png', '.bmp', '.gif', '.tif', '.tiff'):
        img = Image.open(path)
        if img.mode != 'RGB':
            img = img.convert('RGB')
        tmp = path + '.tmppage.pdf'
        img.save(tmp, 'PDF', resolution=150.0)
        writer.append(tmp)
        os.remove(tmp)
    elif ext == '.pdf':
        append_pdf(path)
    else:
        print('WARN skip unsupported: ' + path)
with open(out, 'wb') as f:
    writer.write(f)
print(out)
