from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

root = Path(__file__).resolve().parents[1]
assets = root / "assets"
assets.mkdir(exist_ok=True)
image = Image.new("RGBA", (256, 256), (79, 70, 229, 255))
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((8, 8, 248, 248), radius=62, fill=(79, 70, 229), outline=(151, 145, 255), width=7)
try:
    font = ImageFont.truetype("segoeuib.ttf", 142)
except OSError:
    font = ImageFont.load_default()
box = draw.textbbox((0, 0), "P", font=font)
draw.text(((256-(box[2]-box[0]))/2, (256-(box[3]-box[1]))/2-10), "P", font=font, fill="white")
image.save(assets / "app.png")
image.save(assets / "app.ico", sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])
