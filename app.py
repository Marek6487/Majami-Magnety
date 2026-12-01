import io
import os
import re
import shutil
import time
import urllib.parse
import urllib.request
import uuid
import zipfile
from datetime import datetime
from pathlib import Path

import fitz  # PyMuPDF
from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps
import qrcode
import streamlit as st
import streamlit.components.v1 as components
from streamlit_cropper import st_cropper

ADMIN_TOKEN = "Majami198521"

if st.query_params.get("admin") == ADMIN_TOKEN:
    st.session_state["admin_authenticated"] = True


def send_telegram_order_notification(summary_text: str) -> tuple[bool, str]:
    token = ""
    chat_id = ""
    try:
        if "TELEGRAM_BOT_TOKEN" in st.secrets:
            token = str(st.secrets["TELEGRAM_BOT_TOKEN"]).strip()
        if "TELEGRAM_CHAT_ID" in st.secrets:
            chat_id = str(st.secrets["TELEGRAM_CHAT_ID"]).strip()
    except Exception:
        pass

    if not token:
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not chat_id:
        chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

    if not token or not chat_id:
        return False, "Chýba TELEGRAM_BOT_TOKEN alebo TELEGRAM_CHAT_ID v Secrets."

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": summary_text,
    }).encode("utf-8")

    try:
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            if 200 <= resp.status < 300:
                return True, "OK"
            return False, f"HTTP {resp.status}"
    except Exception as e:
        return False, str(e)


def make_qr_png_bytes(url: str) -> bytes:
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=4,
    )
    qr.add_data(url.strip())
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def normalize_email(raw_email: str) -> str:
    return raw_email.strip()


def format_full_address(city: str, street: str, house_no: str, psc: str) -> str:
    street_part = " ".join(part for part in [street.strip(), house_no.strip()] if part)
    city_part = " ".join(part for part in [psc.strip(), city.strip()] if part)
    return ", ".join(part for part in [street_part, city_part] if part)

# --- CENÍK A POŠTOVNÉ ---
SHIPPING_COST_EUR = 3.50
FREE_SHIPPING_THRESHOLD_EUR = 50.00


def format_eur(val: float) -> str:
    return f"{val:.2f}".replace(".", ",") + " €"


def get_unit_price_eur(total_qty: int) -> float:
    if total_qty <= 0:
        return 0.0
    if total_qty >= 40:
        return 80.00 / 40.0  # 2,00 €/ks
    if total_qty >= 10:
        return 25.00 / 10.0  # 2,50 €/ks (platí aj pre 15 ks -> 2,50 €/ks)
    if total_qty >= 5:
        return 15.00 / 5.0   # 3,00 €/ks (platí pre 5, 6, 7, 8, 9 ks -> 3,00 €/ks)
    if total_qty == 4:
        return 3.30          # 3,30 €/ks -> 13,20 €
    if total_qty == 3:
        return 10.00 / 3.0   # 10,00 € spolu
    return 3.50              # 1–2 ks -> 3,50 €/ks


def calculate_magnets_price(total_qty: int) -> tuple[float, list[tuple[int, float]]]:
    if total_qty <= 0:
        return 0.0, []
    q = int(total_qty)
    if q == 40:
        return 80.00, [(40, 80.00)]
    if q == 10:
        return 25.00, [(10, 25.00)]
    if q == 5:
        return 15.00, [(5, 15.00)]
    if q == 3:
        return 10.00, [(3, 10.00)]
    if q == 1:
        return 3.50, [(1, 3.50)]

    unit_eur = get_unit_price_eur(q)
    total_eur = round(q * unit_eur, 2)
    return total_eur, [(q, total_eur)]


def calculate_order_total(total_qty: int) -> dict:
    magnets_eur, breakdown = calculate_magnets_price(total_qty)
    free_shipping = magnets_eur > FREE_SHIPPING_THRESHOLD_EUR
    shipping_eur = 0.0 if (total_qty <= 0 or free_shipping) else SHIPPING_COST_EUR
    grand_total_eur = round(magnets_eur + shipping_eur, 2)
    return {
        "total_qty": total_qty,
        "magnets_eur": magnets_eur,
        "unit_eur": get_unit_price_eur(total_qty),
        "breakdown": breakdown,
        "shipping_eur": shipping_eur,
        "free_shipping": free_shipping,
        "grand_total_eur": grand_total_eur,
    }


def render_price_table_html(lang: str) -> str:
    if lang == "en":
        rows = [
            ("1 pc", "€3.50"),
            ("from 3 pcs", "€10.00 / €3.33 / pc"),
            ("from 5 pcs", "€15.00 / €3.00 / pc"),
            ("from 10 pcs", "€25.00 / €2.50 / pc"),
            ("from 40 pcs", "€80.00 / €2.00 / pc"),
        ]
        ship_line = "<strong>Shipping:</strong> €3.50 (free over €50.00)<br><strong>Larger orders:</strong> individual price"
        hdr_qty, hdr_price = "Quantity", "Price"
    else:
        rows = [
            ("1 ks", "3,50 €"),
            ("od 3 ks", "10,00 € / 3,33 € / ks"),
            ("od 5 ks", "15,00 € / 3,00 € / ks"),
            ("od 10 ks", "25,00 € / 2,50 € / ks"),
            ("od 40 ks", "80,00 € / 2,00 € / ks"),
        ]
        ship_line = "<strong>Poštovné:</strong> 3,50 € (nad 50,00 € zadarmo)<br><strong>Väčší odber:</strong> cena individuálna"
        hdr_qty, hdr_price = "Počet", "Cena"

    tr_html = "".join(
        f"<tr><td style='padding:6px 12px;border-bottom:1px solid rgba(148,163,184,0.28);font-weight:600;white-space:nowrap;'>{q}</td>"
        f"<td style='padding:6px 12px;border-bottom:1px solid rgba(148,163,184,0.28);font-weight:700;'>{p}</td></tr>"
        for q, p in rows
    )

    return f"""
    <div style="display:inline-block;width:100%;max-width:380px;background:rgba(148,163,184,0.10);border:1px solid rgba(148,163,184,0.35);border-radius:10px;padding:10px 12px;margin-top:4px;">
      <table style="width:100%;border-collapse:collapse;font-size:0.94rem;">
        <thead>
          <tr style="background:rgba(148,163,184,0.18);text-align:left;">
            <th style="padding:6px 12px;border-bottom:2px solid rgba(148,163,184,0.45);">{hdr_qty}</th>
            <th style="padding:6px 12px;border-bottom:2px solid rgba(148,163,184,0.45);">{hdr_price}</th>
          </tr>
        </thead>
        <tbody>{tr_html}</tbody>
      </table>
      <div style="margin-top:8px;padding-top:6px;font-size:0.88rem;line-height:1.45;">
        {ship_line}
      </div>
    </div>
    """

st.set_page_config(
    page_title="Majami Laser – Fotomagnetky",
    page_icon="🧲",
    layout="wide",
)

# --- PREKLADY SK / EN ---
TEXTS = {
    "sk": {
        "app_subtitle": "Rýchla objednávka a tlač magnetiek",
        "tab_customer": "📱 Zákazník",
        "tab_admin": "🖨️ Tlač",
        "cust_sub": "Nahrajte svoje fotky na magnetku",
        "cust_cap": "Rozmer fotomagnetky: 6,5 × 9 cm.",
        "qty_label": "Počet kusov tejto fotky",
        "orient_label": "Orientácia fotky",
        "orient_portrait": "Na dĺžku 6.5x9",
        "orient_landscape": "Na šírku 9x6.5",
        "upload_label": "Vyberte fotku",
        "step1_title": "**1. Upravte výrez fotky (posuňte alebo zmeňte veľkosť rámika):**",
        "rotate_btn": "🔄 Otočiť fotku o 90°",
        "zoom_frame": "Veľkosť rámika (priblíženie výrezu)",
        "pan_x": "Posun rámika vľavo / vpravo",
        "pan_y": "Posun rámika hore / dole",
        "step2_title": "**2. Náhľad výsledného orezu na magnetku:**",
        "preview_cap": "Náhľad výsledného orezu na magnetku",
        "expander_title": "✨ Úprava jasu a farieb (voliteľné)",
        "brightness": "Jas fotky",
        "contrast": "Kontrast",
        "saturation": "Sýtosť farieb (0 = čiernobiela)",
        "sharpness": "Doostrenie",
        "dpi_low": "Nízke rozlíšenie výrezu ({w} × {h} px, cca {dpi} DPI). Fotka môže byť po vytlačení menej ostrá – odporúčame vybrať originál z telefónu.",
        "dpi_med": "Stredné rozlíšenie výrezu ({w} × {h} px, cca {dpi} DPI).",
        "dpi_ok": "Rozlíšenie výrezu: {w} × {h} px (cca {dpi} DPI – vhodné na tlač).",
        "add_to_list": "➕ Uložiť fotku do zoznamu",
        "cart_header": "**Pridané fotky v objednávke ({count} fotiek, spolu {pcs} ks):**",
        "pcs_unit": "ks",
        "remove_btn": "🗑️ Odobrať",
        "price_list_title": "💶 Cenník magnetiek",
        "price_list_items": "• 1 ks = 3,50 €  |  • 3 ks = 10,00 €  |  • 5 ks = 15,00 €  |  • 10 ks = 25,00 €  |  • 40 ks = 80,00 €\n• Poštovné: 3,50 € (pri objednávke nad 50,00 € poštovné zadarmo)",
        "summary_header": "**Celková suma objednávky:**",
        "summary_magnets": "Magnetky ({pcs} ks)",
        "delivery_label": "Spôsob prevzatia",
        "delivery_post": "Poštou (3,50 €, nad 50,00 € zadarmo)",
        "delivery_pickup": "Väčší odber (cena individuálna)",
        "summary_shipping": "Poštovné",
        "summary_free_shipping": "Zadarmo (nad 50,00 €)",
        "summary_individual": "Individuálna",
        "summary_total": "Výsledná suma na úhradu",
        "free_shipping_banner": "🎉 Máte objednávku nad 50,00 € – poštovné máte zadarmo a nezapočítava sa do výslednej sumy.",
        "pickup_banner": "🤝 Pri väčšom odbere je cena individuálna – dohodneme ju priamo s vami.",
        "contact_header": "**Údaje pre odoslanie a kontakt:**",
        "name_label": "Meno a priezvisko *",
        "name_ph": "napr. Ján Novák",
        "phone_label": "Telefónne číslo",
        "phone_ph": "napr. 0900 123 456",
        "email_label": "E-mail",
        "email_ph": "napr. jan.novak@email.sk",
        "invoice_info": "📄 Faktúra vám príde na e-mail a po jej úhrade objednávku odosielame.",
        "city_label": "Mesto",
        "city_ph": "napr. Preseľany",
        "street_label": "Ulica",
        "street_ph": "napr. Hlavná",
        "house_no_label": "Číslo domu",
        "house_no_ph": "napr. 12",
        "psc_label": "PSČ",
        "psc_ph": "napr. 956 12",
        "missing_required": "Prosím vyplňte povinné pole označené hviezdičkou (*): Meno a priezvisko.",
        "submit_btn": "✅ Odoslať fotky na výrobu",
        "sent_msg": "Odoslané! Ďakujeme za objednávku.",
        "default_cust": "Zákazník",
    },
    "en": {
        "app_subtitle": "Quick Photo Magnet Order & Print",
        "tab_customer": "📱 Customer",
        "tab_admin": "🖨️ Print",
        "cust_sub": "Upload your photos for a fridge magnet",
        "cust_cap": "Photo magnet size: 6.5 × 9 cm.",
        "qty_label": "Quantity of this photo",
        "orient_label": "Photo orientation",
        "orient_portrait": "Na dĺžku 6.5x9",
        "orient_landscape": "Na šírku 9x6.5",
        "upload_label": "Choose a photo",
        "step1_title": "**1. Adjust the photo crop (move or resize the frame):**",
        "rotate_btn": "🔄 Rotate photo 90°",
        "zoom_frame": "Frame size (crop zoom)",
        "pan_x": "Move frame left / right",
        "pan_y": "Move frame up / down",
        "step2_title": "**2. Preview of the final magnet crop:**",
        "preview_cap": "Final magnet crop preview",
        "expander_title": "✨ Brightness & color adjustments (optional)",
        "brightness": "Brightness",
        "contrast": "Contrast",
        "saturation": "Color saturation (0 = black & white)",
        "sharpness": "Sharpness",
        "dpi_low": "Low crop resolution ({w} × {h} px, approx. {dpi} DPI). The printed photo may look softer – we recommend selecting the original file from your phone.",
        "dpi_med": "Medium crop resolution ({w} × {h} px, approx. {dpi} DPI).",
        "dpi_ok": "Crop resolution: {w} × {h} px (approx. {dpi} DPI – suitable for printing).",
        "add_to_list": "➕ Save photo to list",
        "cart_header": "**Added photos in order ({count} photos, {pcs} pcs total):**",
        "pcs_unit": "pcs",
        "remove_btn": "🗑️ Remove",
        "price_list_title": "💶 Magnet Price List",
        "price_list_items": "• 1 pc = €3.50  |  • 3 pcs = €10.00  |  • 5 pcs = €15.00  |  • 10 pcs = €25.00  |  • 40 pcs = €80.00\n• Shipping: €3.50 (free shipping over €50.00)",
        "summary_header": "**Order Total Summary:**",
        "summary_magnets": "Magnets ({pcs} pcs)",
        "delivery_label": "Delivery method",
        "delivery_post": "Post (€3.50, free over €50.00)",
        "delivery_pickup": "In-person / bulk pickup (individual price)",
        "summary_shipping": "Shipping",
        "summary_free_shipping": "Free (over €50.00)",
        "summary_individual": "Individual",
        "summary_total": "Total to pay",
        "free_shipping_banner": "🎉 Your order is over €50.00 – shipping is free and not included in the total.",
        "pickup_banner": "🤝 For in-person / bulk pickup, pricing is individual and agreed directly with you.",
        "contact_header": "**Shipping & contact details:**",
        "name_label": "Full name *",
        "name_ph": "e.g. John Smith",
        "phone_label": "Phone number",
        "phone_ph": "e.g. +421 900 123 456",
        "email_label": "E-mail",
        "email_ph": "e.g. john@email.com",
        "invoice_info": "📄 Your invoice will be sent by e-mail and we ship your order after payment.",
        "city_label": "City",
        "city_ph": "e.g. Preseľany",
        "street_label": "Street",
        "street_ph": "e.g. Main St",
        "house_no_label": "House number",
        "house_no_ph": "e.g. 12",
        "psc_label": "Postal code / ZIP",
        "psc_ph": "e.g. 956 12",
        "missing_required": "Please fill in the required field marked with (*): Full name.",
        "submit_btn": "✅ Send photos for production",
        "sent_msg": "Sent! Thank you for your order.",
        "default_cust": "Customer",
    },
}

if "lang" not in st.session_state:
    st.session_state["lang"] = "sk"

BASE_DIR = Path(__file__).parent
FONT_PATH = BASE_DIR / "ARIAL.TTF"
FONT_SIZE = 28
ORDERS_DIR = BASE_DIR / "objednavky"
ORDERS_DIR.mkdir(exist_ok=True)

ADMIN_PASSWORD = "Majami198521"

BACKUP_DIR = ORDERS_DIR.parent / "zalohy_objednavok"


def _sanitize_zip_folder_name(raw_name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", raw_name.strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned or "Zakaznik"


def _format_slovak_meta(meta_text: str) -> str:
    meta: dict[str, str] = {}
    for line in meta_text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            meta[k.strip()] = v.strip()

    orient_raw = meta.get("orient", "")
    orient_sk = "Na dĺžku (6,5 × 9 cm)" if orient_raw == "portrait" else ("Na šírku (9 × 6,5 cm)" if orient_raw == "landscape" else orient_raw)

    delivery_raw = meta.get("delivery", "")
    delivery_sk = "Väčší odber" if delivery_raw == "pickup" else ("Poštou" if delivery_raw == "post" else delivery_raw)

    total_raw = meta.get("order_total_eur", "")
    if total_raw == "individual":
        total_sk = "Individuálna"
    elif total_raw:
        total_sk = total_raw.replace(".", ",") + " €"
    else:
        total_sk = ""

    printed_sk = "Áno" if meta.get("printed", "false").lower() == "true" else "Nie"

    city = meta.get("city", "")
    street = meta.get("street", "")
    house_no = meta.get("house_no", "")
    psc = meta.get("psc", "")
    full_addr = meta.get("address", "") or format_full_address(city, street, house_no, psc)

    rows = [
        ("Meno a priezvisko", meta.get("name", "")),
        ("Telefónne číslo", meta.get("phone", "")),
        ("E-mail", meta.get("email", "")),
        ("Mesto", city),
        ("Ulica", street),
        ("Číslo domu", house_no),
        ("PSČ", psc),
        ("Celá adresa", full_addr),
        ("Počet kusov", meta.get("qty", "")),
        ("Orientácia", orient_sk),
        ("Spôsob prevzatia", delivery_sk),
        ("Celková suma objednávky", total_sk),
        ("Čas objednávky", meta.get("time", "")),
        ("Vytlačené", printed_sk),
    ]
    return "\n".join(f"{label}: {val}" for label, val in rows if val != "")


def create_orders_backup_zip() -> tuple[Path, int]:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_path = BACKUP_DIR / f"zaloha_magnetky_{timestamp}.zip"

    order_folders = sorted([p for p in ORDERS_DIR.iterdir() if p.is_dir()])

    # Zistíme, koľko rôznych objednávok má rovnaký zákazník, aby sa pri opakovaných objednávkach
    # v zálohovacom ZIP-e nezlúčili do jedného priečinka bez rozlíšenia.
    customer_batches: dict[str, set[str]] = {}
    folder_info: list[tuple[Path, str, str]] = []
    for folder in order_folders:
        meta_file = folder / "meta.txt"
        cust_name = "Zákazník"
        if meta_file.exists():
            for line in meta_file.read_text(encoding="utf-8").splitlines():
                if line.startswith("name="):
                    cust_name = line.split("=", 1)[1].strip() or "Zákazník"
                    break
        parts = folder.name.split("_")
        batch_id = f"{parts[0]}_{parts[1]}" if len(parts) >= 2 else folder.name
        customer_batches.setdefault(cust_name, set()).add(batch_id)
        folder_info.append((folder, cust_name, batch_id))

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for folder, cust_name, batch_id in folder_info:
            safe_cust = _sanitize_zip_folder_name(cust_name)
            if len(customer_batches.get(cust_name, set())) > 1:
                # Ak má ten istý zákazník viac objednávok z rôznych časov, pridáme dátum/čas objednávky
                parts = batch_id.split("_")
                if len(parts) == 2 and len(parts[0]) == 8 and len(parts[1]) == 6:
                    pretty_dt = f"{parts[0][6:8]}.{parts[0][4:6]}.{parts[0][0:4]} {parts[1][0:2]}-{parts[1][2:4]}"
                    top_folder = f"{safe_cust} ({pretty_dt})"
                else:
                    top_folder = f"{safe_cust} ({batch_id})"
            else:
                top_folder = safe_cust

            for file_path in sorted(folder.rglob("*")):
                if file_path.is_file():
                    rel = file_path.relative_to(folder)
                    if rel.name == "meta.txt":
                        sk_meta_text = _format_slovak_meta(file_path.read_text(encoding="utf-8"))
                        arcname = f"{top_folder}/{folder.name}/udaje_objednavky.txt"
                        zf.writestr(arcname, sk_meta_text.encode("utf-8"))
                    else:
                        arcname = f"{top_folder}/{folder.name}/{rel.as_posix()}"
                        zf.write(file_path, arcname=arcname)

    return zip_path, len(order_folders)


def delete_printed_orders(orders_list: list[dict], allowed_ids: set[str] | None = None) -> int:
    deleted_count = 0
    for o in orders_list:
        if o.get("printed") and (allowed_ids is None or str(o["id"]) in allowed_ids):
            order_dir = ORDERS_DIR / str(o["id"])
            if order_dir.exists() and order_dir.is_dir():
                shutil.rmtree(order_dir)
                deleted_count += 1
    return deleted_count


# Šablóny na A4
TEMPLATE_PATHS = {
    1: BASE_DIR / "sablona 1.pdf",
    2: BASE_DIR / "sablona 2.pdf",
    3: BASE_DIR / "sablona 3.pdf",
    4: BASE_DIR / "sablona 4.pdf",
    5: BASE_DIR / "sablona 5.pdf",
}

# Rozmery v milimetroch (A4 = 210 x 297 mm)
A4_W_MM = 210.0
A4_H_MM = 297.0
DPI = 300


def mm_to_px(mm: float) -> int:
    return int(round((mm / 25.4) * DPI))


# Rozmery vnútornej fotky (69 x 94 mm)
INNER_W_MM = 69.0
INNER_H_MM = 94.0

# 5 pozícií na A4 (x_mm, y_mm, w_mm, h_mm, rot)
SLOTS_MM = [
    {"x": 12.0, "y": 13.5,  "w": 94.0, "h": 69.0, "rot": 0},
    {"x": 12.0, "y": 112.8, "w": 94.0, "h": 69.0, "rot": 0},
    {"x": 12.0, "y": 215.0, "w": 94.0, "h": 69.0, "rot": 0},
    {"x": 129.5, "y": 12.0, "w": 69.0, "h": 94.0, "rot": 0},
    {"x": 129.5, "y": 190.0, "w": 69.0, "h": 94.0, "rot": 0},
]

SLOTS_4_MM = [
    {"x": 20.1,  "y": 12.0,   "w": 69.0, "h": 94.0, "rot": 0},
    {"x": 120.3, "y": 12.0,   "w": 69.0, "h": 94.0, "rot": 0},
    {"x": 20.1,  "y": 191.01, "w": 69.0, "h": 94.0, "rot": 0},
    {"x": 120.3, "y": 191.01, "w": 69.0, "h": 94.0, "rot": 0},
]

SLOTS_1_MM = [
    {"x": 20.1, "y": 12.0, "w": 69.0, "h": 94.0, "rot": 0},
]

SLOTS_2_MM = [
    {"x": 20.1,  "y": 12.0, "w": 69.0, "h": 94.0, "rot": 0},
    {"x": 120.3, "y": 12.0, "w": 69.0, "h": 94.0, "rot": 0},
]

SLOTS_3_MM = [
    {"x": 20.1,  "y": 12.0,   "w": 69.0, "h": 94.0, "rot": 0},
    {"x": 120.3, "y": 12.0,   "w": 69.0, "h": 94.0, "rot": 0},
    {"x": 20.1,  "y": 191.01, "w": 69.0, "h": 94.0, "rot": 0},
]

SLOTS_BY_COUNT = {
    5: SLOTS_MM,
    4: SLOTS_4_MM,
    3: SLOTS_3_MM,
    2: SLOTS_2_MM,
    1: SLOTS_1_MM,
}

LABEL_POS_BY_COUNT = {
    1: {
        0: (50.0, 4.0),
    },
    2: {
        0: (50.0, 4.0),
        1: (150.0, 4.0),
    },
    3: {
        0: (50.0, 4.0),
        1: (150.0, 4.0),
        2: (50.0, 183.0),
    },
    4: {
        0: (50.0, 4.0),
        1: (150.0, 4.0),
        2: (50.0, 183.0),
        3: (150.0, 183.0),
    },
    5: {
        0: (52.0, 5.0),
        1: (52.0, 104.6),
        2: (52.0, 206.6),
        3: (160, 4.0),
        4: (160, 182.0),
    },
}


def load_orders():
    orders = []
    for folder in sorted(ORDERS_DIR.iterdir(), reverse=True):
        if folder.is_dir():
            meta_file = folder / "meta.txt"
            img_file = folder / "cropped.png"
            if meta_file.exists() and img_file.exists():
                lines = meta_file.read_text(encoding="utf-8").splitlines()
                meta = {}
                for line in lines:
                    if "=" in line:
                        k, v = line.split("=", 1)
                        meta[k] = v
                city = meta.get("city", "")
                street = meta.get("street", "")
                house_no = meta.get("house_no", "")
                psc = meta.get("psc", "")
                full_addr = meta.get("address", "") or format_full_address(city, street, house_no, psc)
                orders.append({
                    "id": folder.name,
                    "name": meta.get("name", "Zákazník"),
                    "phone": meta.get("phone", ""),
                    "email": meta.get("email", ""),
                    "city": city,
                    "street": street,
                    "house_no": house_no,
                    "psc": psc,
                    "address": full_addr,
                    "qty": int(meta.get("qty", "1")),
                    "orient": meta.get("orient", "portrait"),
                    "time": meta.get("time", ""),
                    "printed": meta.get("printed", "false") == "true",
                    "img_path": img_file,
                    "meta_path": meta_file,
                })
    return orders


def mark_printed(order_id: str, printed: bool = True):
    meta_file = ORDERS_DIR / order_id / "meta.txt"
    if meta_file.exists():
        lines = meta_file.read_text(encoding="utf-8").splitlines()
        new_lines = [l for l in lines if not l.startswith("printed=")]
        new_lines.append(f"printed={'true' if printed else 'false'}")
        meta_file.write_text("\n".join(new_lines), encoding="utf-8")


def fit_photo_to_slot(photo: Image.Image, orient: str, slot: dict) -> tuple[Image.Image, int, int, int, int]:
    target_w_px = mm_to_px(slot["w"])
    target_h_px = mm_to_px(slot["h"])

    rot = int(slot.get("rot", 0)) % 360
    if rot != 0:
        photo = photo.rotate(rot, expand=True)

    photo_is_landscape = (orient == "landscape") or (photo.width > photo.height)
    slot_is_landscape = target_w_px > target_h_px

    if photo_is_landscape != slot_is_landscape:
        photo = photo.rotate(90, expand=True)

    fitted = ImageOps.fit(
        photo,
        (target_w_px, target_h_px),
        method=Image.Resampling.LANCZOS,
    )

    px = mm_to_px(slot["x"])
    py = mm_to_px(slot["y"])
    return fitted, px, py, target_w_px, target_h_px


def render_a4_png_bytes(slot_items: list[dict]) -> bytes:
    count = len(slot_items)
    active_template = TEMPLATE_PATHS.get(count, TEMPLATE_PATHS[5])
    active_slots = SLOTS_BY_COUNT.get(count, SLOTS_MM)

    if not active_template.exists():
        active_template = TEMPLATE_PATHS[5]

    if not active_template.exists():
        raise FileNotFoundError(f"Nenašiel sa súbor šablóny: {active_template}")

    doc = fitz.open(str(active_template))
    page = doc[0]
    zoom = DPI / 72.0
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    sheet_img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
    sheet_img = sheet_img.resize((mm_to_px(A4_W_MM), mm_to_px(A4_H_MM)), Image.Resampling.LANCZOS)
    doc.close()

    sheet_label_pos = LABEL_POS_BY_COUNT.get(count, {})
    draw = ImageDraw.Draw(sheet_img)

    font = None
    candidate_fonts = [
        FONT_PATH,
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ]
    for fp in candidate_fonts:
        if fp.exists():
            try:
                font = ImageFont.truetype(str(fp), FONT_SIZE)
                break
            except Exception:
                pass

    if font is None:
        font = ImageFont.load_default()

    for idx, slot in enumerate(active_slots):
        if idx >= len(slot_items) or slot_items[idx] is None:
            continue

        item = slot_items[idx]
        photo = ImageOps.exif_transpose(Image.open(item["img_path"])).convert("RGB")
        orient = item.get("orient", "portrait")

        fitted, px, py, _, _ = fit_photo_to_slot(photo, orient, slot)
        sheet_img.paste(fitted, (px, py))

        label_text = item.get("label", f"Foto {idx + 1}")
        if idx in sheet_label_pos:
            x_mm, y_mm = sheet_label_pos[idx]
            lx = mm_to_px(x_mm)
            ly = mm_to_px(y_mm)
        else:
            lx = px
            ly = max(mm_to_px(4.0), py - mm_to_px(8.0))

        draw.text((lx, ly), label_text, fill=(0, 0, 0), font=font)

    img_buf = io.BytesIO()
    sheet_img.save(img_buf, format="PNG", dpi=(DPI, DPI), optimize=True)
    return img_buf.getvalue()


def render_multi_page_a4_png(all_items: list[dict]) -> tuple[bytes, str, str]:
    chunks = [all_items[i : i + 5] for i in range(0, len(all_items), 5)]
    stamp = datetime.now().strftime("%H%M%S")

    if len(chunks) == 1:
        png_bytes = render_a4_png_bytes(chunks[0])
        return png_bytes, f"magnetky_A4_{stamp}.png", "image/png"

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, chunk in enumerate(chunks, start=1):
            png_bytes = render_a4_png_bytes(chunk)
            zf.writestr(f"magnetky_A4_strana_{idx}.png", png_bytes)

    return zip_buf.getvalue(), f"magnetky_A4_{stamp}.zip", "application/zip"


def pil_to_png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG", dpi=(DPI, DPI), optimize=True)
    return buf.getvalue()


# --- PREPÍNAČ JAZYKA HORE ---
col_head_title, col_head_lang = st.columns([4, 1])
with col_head_lang:
    selected_lang = st.radio(
        "Jazyk / Language",
        options=["sk", "en"],
        format_func=lambda x: "🇸🇰 SK" if x == "sk" else "🇬🇧 EN",
        horizontal=True,
        label_visibility="collapsed",
        key="lang",
    )

T = TEXTS[selected_lang]

with col_head_title:
    import base64
    _logo_png = BASE_DIR / "logo_majami_studio.png"
    _logo_jpg = BASE_DIR / "logo_majami_studio.jpg"
    _chosen_logo = _logo_png if _logo_png.exists() else _logo_jpg
    if _chosen_logo.exists():
        _b64 = base64.b64encode(_chosen_logo.read_bytes()).decode("ascii")
        _mime = "image/png" if _chosen_logo.suffix.lower() == ".png" else "image/jpeg"
        st.markdown(
            f"""
            <style>
            .majami-logo-img {{
                width: 320px;
                max-width: 100%;
                height: auto;
                display: block;
                margin-bottom: 4px;
            }}
            @media (prefers-color-scheme: dark) {{
                .majami-logo-img {{
                    filter: brightness(0) invert(1);
                }}
            }}
            [data-theme="dark"] .majami-logo-img {{
                filter: brightness(0) invert(1);
            }}
            </style>
            <img src="data:{_mime};base64,{_b64}" alt="Majami studio" class="majami-logo-img" />
            """,
            unsafe_allow_html=True,
        )
    else:
        st.markdown("### Majami studio")
    st.markdown(f"<div style='font-size:1.05rem;font-weight:500;margin-top:-2px;margin-bottom:6px;'>{T['app_subtitle']}</div>", unsafe_allow_html=True)

# CSS: zarovná záložku "Tlač" na pravý okraj riadku so záložkami
st.markdown(
    """
    <style>
    div[data-testid="stTabs"] [role="tablist"],
    div[data-baseweb="tab-list"] {
        display: flex !important;
        width: 100% !important;
    }
    div[data-testid="stTabs"] [role="tablist"] > button:last-child,
    div[data-testid="stTabs"] [role="tablist"] > div:last-child,
    div[data-baseweb="tab-list"] > button:last-child,
    div[data-baseweb="tab-list"] > div:last-child {
        margin-left: auto !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

tab_customer, tab_admin = st.tabs([T["tab_customer"], T["tab_admin"]])

with tab_customer:
    st.subheader(T["cust_sub"])
    st.caption(T["cust_cap"])
    with st.expander(T["price_list_title"], expanded=False):
        st.markdown(render_price_table_html(selected_lang), unsafe_allow_html=True)

    if "pocitadlo_nahratia" not in st.session_state:
        st.session_state["pocitadlo_nahratia"] = 0
    for k, default_v in [
        ("ulozene_meno_zakaznika", ""),
        ("ulozene_telefon_zakaznika", ""),
        ("ulozene_email_zakaznika", ""),
        ("ulozene_mesto_zakaznika", ""),
        ("ulozene_ulica_zakaznika", ""),
        ("ulozene_cislo_domu_zakaznika", ""),
        ("ulozene_psc_zakaznika", ""),
    ]:
        if k not in st.session_state:
            st.session_state[k] = default_v
    if "rotacia_90" not in st.session_state:
        st.session_state["rotacia_90"] = 0
    if "kosik_fotiek" not in st.session_state:
        st.session_state["kosik_fotiek"] = []

    upload_key = f"nahratie_{st.session_state['pocitadlo_nahratia']}"
    if st.session_state.get("posledny_upload_key") != upload_key:
        st.session_state["posledny_upload_key"] = upload_key
        st.session_state["rotacia_90"] = 0

    col1, col2 = st.columns(2)
    with col1:
        qty = st.number_input(
            T["qty_label"],
            min_value=1,
            max_value=20,
            value=1,
            step=1,
            key=f"qty_{st.session_state['pocitadlo_nahratia']}",
        )
    with col2:
        orient = st.radio(
            T["orient_label"],
            options=["portrait", "landscape"],
            format_func=lambda x: T["orient_portrait"] if x == "portrait" else T["orient_landscape"],
            horizontal=True,
        )

    uploaded_file = st.file_uploader(
        T["upload_label"],
        type=["jpg", "jpeg", "png", "webp"],
        key=upload_key,
    )

    if uploaded_file is not None:
        raw_img = Image.open(uploaded_file)
        raw_img = ImageOps.exif_transpose(raw_img).convert("RGB")

        if st.session_state["rotacia_90"] != 0:
            raw_img = raw_img.rotate(-st.session_state["rotacia_90"], expand=True)

        # Zmenšený náhľad (max 320 px), aby sa celá veľká fotka aj s rámikom zmestila na displej mobilu
        preview_img = raw_img.copy()
        preview_img.thumbnail((320, 320))

        aspect = (69, 94) if orient == "portrait" else (94, 69)

        st.markdown(T["step1_title"])
        if st.button(T["rotate_btn"], key=f"rot_btn_{st.session_state['pocitadlo_nahratia']}"):
            st.session_state["rotacia_90"] = (st.session_state["rotacia_90"] + 90) % 360
            st.rerun()

        # Výpočet predvoleného vycentrovaného rámika (default_coords)
        pw, ph = preview_img.size
        target_ratio = aspect[0] / aspect[1]
        if (pw / ph) > target_ratio:
            def_h = ph
            def_w = int(round(def_h * target_ratio))
        else:
            def_w = pw
            def_h = int(round(def_w / target_ratio))

        # Ovládanie veľkosti (zoomu) a polohy rámika posuvníkmi (ľahké na mobile aj myši)
        col_zf, _ = st.columns([1, 1])
        with col_zf:
            zoom_frame = st.slider(
                T["zoom_frame"],
                min_value=1.0,
                max_value=2.5,
                value=1.0,
                step=0.05,
                key=f"zframe_{st.session_state['pocitadlo_nahratia']}",
            )
        box_w = max(20, int(round(def_w / zoom_frame)))
        box_h = max(20, int(round(def_h / zoom_frame)))

        col_fx, col_fy = st.columns(2)
        with col_fx:
            pos_x_pct = st.slider(
                T["pan_x"],
                min_value=-100,
                max_value=100,
                value=0,
                step=2,
                key=f"fpx_{st.session_state['pocitadlo_nahratia']}",
            )
        with col_fy:
            pos_y_pct = st.slider(
                T["pan_y"],
                min_value=-100,
                max_value=100,
                value=0,
                step=2,
                key=f"fpy_{st.session_state['pocitadlo_nahratia']}",
            )

        max_dx = max(0.0, (pw - box_w) / 2.0)
        max_dy = max(0.0, (ph - box_h) / 2.0)
        def_x = int(round((pw - box_w) / 2.0 + (pos_x_pct / 100.0) * max_dx))
        def_y = int(round((ph - box_h) / 2.0 + (pos_y_pct / 100.0) * max_dy))
        def_x = max(0, min(pw - box_w, def_x))
        def_y = max(0, min(ph - box_h, def_y))

        crop_box = st_cropper(
            preview_img,
            realtime_update=True,
            box_color="#FF4B4B",
            aspect_ratio=aspect,
            return_type="box",
            default_coords=(def_x, def_x + box_w, def_y, def_y + box_h),
            key=(
                f"cropper_{st.session_state['pocitadlo_nahratia']}_"
                f"{st.session_state['rotacia_90']}_{orient}_"
                f"{zoom_frame}_{pos_x_pct}_{pos_y_pct}"
            ),
        )

        if orient == "portrait":
            final_w, final_h = mm_to_px(INNER_W_MM), mm_to_px(INNER_H_MM)
        else:
            final_w, final_h = mm_to_px(INNER_H_MM), mm_to_px(INNER_W_MM)

        scale_x = raw_img.width / preview_img.width
        scale_y = raw_img.height / preview_img.height

        left = max(0, int(round(crop_box["left"] * scale_x)))
        top = max(0, int(round(crop_box["top"] * scale_y)))
        right = min(raw_img.width, int(round((crop_box["left"] + crop_box["width"]) * scale_x)))
        bottom = min(raw_img.height, int(round((crop_box["top"] + crop_box["height"]) * scale_y)))

        cropped_raw = raw_img.crop((left, top, right, bottom))

        eff_dpi_w = (cropped_raw.width / (final_w / DPI)) if final_w else DPI
        eff_dpi_h = (cropped_raw.height / (final_h / DPI)) if final_h else DPI
        eff_dpi = int(round(min(eff_dpi_w, eff_dpi_h)))

        # Výsledný náhľad magnetky
        st.markdown(T["step2_title"])
        preview_placeholder = st.empty()

        # Všetky úpravy (jas, kontrast, farby, doostrenie) zabalené v jednom rozbaľovacom paneli pod náhľadom
        with st.expander(T["expander_title"], expanded=False):
            brightness = st.slider(
                T["brightness"],
                min_value=0.5,
                max_value=1.5,
                value=1.0,
                step=0.05,
                key=f"jas_{st.session_state['pocitadlo_nahratia']}",
            )
            contrast = st.slider(
                T["contrast"],
                min_value=0.5,
                max_value=1.5,
                value=1.0,
                step=0.05,
                key=f"kontrast_{st.session_state['pocitadlo_nahratia']}",
            )
            saturation = st.slider(
                T["saturation"],
                min_value=0.0,
                max_value=1.6,
                value=1.0,
                step=0.05,
                key=f"sytost_{st.session_state['pocitadlo_nahratia']}",
            )
            sharpness = st.slider(
                T["sharpness"],
                min_value=0.5,
                max_value=2.0,
                value=1.0,
                step=0.05,
                key=f"doostrenie_{st.session_state['pocitadlo_nahratia']}",
            )

        if brightness != 1.0:
            cropped_raw = ImageEnhance.Brightness(cropped_raw).enhance(brightness)
        if contrast != 1.0:
            cropped_raw = ImageEnhance.Contrast(cropped_raw).enhance(contrast)
        if saturation != 1.0:
            cropped_raw = ImageEnhance.Color(cropped_raw).enhance(saturation)
        if sharpness != 1.0:
            cropped_raw = ImageEnhance.Sharpness(cropped_raw).enhance(sharpness)

        final_img = cropped_raw.resize((final_w, final_h), Image.Resampling.LANCZOS)
        preview_placeholder.image(final_img, caption=T["preview_cap"], width=240)

        if eff_dpi < 150:
            st.warning(T["dpi_low"].format(w=cropped_raw.width, h=cropped_raw.height, dpi=eff_dpi))
        elif eff_dpi < 250:
            st.info(T["dpi_med"].format(w=cropped_raw.width, h=cropped_raw.height, dpi=eff_dpi))
        else:
            st.caption(T["dpi_ok"].format(w=cropped_raw.width, h=cropped_raw.height, dpi=eff_dpi))

        if st.button(T["add_to_list"], type="secondary", use_container_width=True):
            st.session_state["kosik_fotiek"].append({
                "uid": uuid.uuid4().hex[:8],
                "png_bytes": pil_to_png_bytes(final_img),
                "qty": int(qty),
                "orient": orient,
            })
            st.session_state["pocitadlo_nahratia"] += 1
            st.session_state["rotacia_90"] = 0
            st.rerun()

    # --- PREHĽAD PRIDANÝCH FOTIEK A KONTAKTNÉ ÚDAJE DOLE ---
    kosik = st.session_state["kosik_fotiek"]
    if kosik:
        st.divider()
        celkom_ks = sum(item["qty"] for item in kosik)
        st.markdown(T["cart_header"].format(count=len(kosik), pcs=celkom_ks))

        remove_uid = None
        cols_per_row = 5
        for start_i in range(0, len(kosik), cols_per_row):
            row_items = kosik[start_i : start_i + cols_per_row]
            cols = st.columns(cols_per_row)
            for idx_in_row, item in enumerate(row_items):
                with cols[idx_in_row]:
                    st.image(item["png_bytes"], use_container_width=True)
                    st.markdown(f"**{item['qty']} {T['pcs_unit']}**")
                    if st.button(T["remove_btn"], key=f"rm_{item['uid']}", use_container_width=True):
                        remove_uid = item["uid"]

        if remove_uid is not None:
            st.session_state["kosik_fotiek"] = [
                x for x in st.session_state["kosik_fotiek"] if x["uid"] != remove_uid
            ]
            st.rerun()

        delivery_mode = st.radio(
            T["delivery_label"],
            options=["post", "pickup"],
            format_func=lambda x: T["delivery_post"] if x == "post" else T["delivery_pickup"],
            horizontal=True,
            key="delivery_mode_radio",
        )
        is_pickup = delivery_mode == "pickup"

        calc = calculate_order_total(celkom_ks)
        st.divider()
        st.markdown(T["summary_header"])
        s_col1, s_col2, s_col3 = st.columns(3)
        with s_col1:
            st.metric(
                label=T["summary_magnets"].format(pcs=celkom_ks),
                value=T["summary_individual"] if is_pickup else format_eur(calc["magnets_eur"]),
                delta=None if is_pickup else (format_eur(calc["unit_eur"]) + (" / ks" if selected_lang == "sk" else " / pc")),
                delta_color="off",
            )
        with s_col2:
            st.metric(
                label=T["summary_shipping"],
                value=format_eur(0.0) if is_pickup else (T["summary_free_shipping"] if calc["free_shipping"] else format_eur(calc["shipping_eur"])),
            )
        with s_col3:
            st.metric(
                label=T["summary_total"],
                value=T["summary_individual"] if is_pickup else format_eur(calc["grand_total_eur"]),
            )

        if is_pickup:
            st.info(T["pickup_banner"])
        elif calc["free_shipping"]:
            st.success(T["free_shipping_banner"])

        st.divider()
        st.markdown(T["contact_header"])
        c_det1, c_det2 = st.columns(2)
        with c_det1:
            customer_name = st.text_input(
                T["name_label"],
                placeholder=T["name_ph"],
                key="ulozene_meno_zakaznika",
            )
            customer_email = st.text_input(
                T["email_label"],
                placeholder=T["email_ph"],
                key="ulozene_email_zakaznika",
            )
        with c_det2:
            customer_phone = st.text_input(
                T["phone_label"],
                placeholder=T["phone_ph"],
                key="ulozene_telefon_zakaznika",
            )
            customer_city = st.text_input(
                T["city_label"],
                placeholder=T["city_ph"],
                key="ulozene_mesto_zakaznika",
            )

        c_addr1, c_addr2, c_addr3 = st.columns([2, 1, 1])
        with c_addr1:
            customer_street = st.text_input(
                T["street_label"],
                placeholder=T["street_ph"],
                key="ulozene_ulica_zakaznika",
            )
        with c_addr2:
            customer_house_no = st.text_input(
                T["house_no_label"],
                placeholder=T["house_no_ph"],
                key="ulozene_cislo_domu_zakaznika",
            )
        with c_addr3:
            customer_psc = st.text_input(
                T["psc_label"],
                placeholder=T["psc_ph"],
                key="ulozene_psc_zakaznika",
            )

        st.markdown(
            f"""
            <div style="
                background-color: rgba(43, 108, 176, 0.14);
                border-left: 4px solid #3B82F6;
                padding: 11px 14px;
                border-radius: 6px;
                font-size: 0.94rem;
                margin-top: 10px;
                margin-bottom: 10px;
            ">
                {T["invoice_info"]}
            </div>
            """,
            unsafe_allow_html=True,
        )
        components.html(
            """
            <script>
            (function() {
                const mapping = [
                    { keys: ["meno a priezvisko", "full name"], ac: "name", nameAttr: "name" },
                    { keys: ["telefón", "phone"], ac: "tel", nameAttr: "phone" },
                    { keys: ["e-mail", "email"], ac: "email", nameAttr: "email" },
                    { keys: ["mesto", "city"], ac: "address-level2", nameAttr: "city" },
                    { keys: ["ulica", "street"], ac: "address-line1", nameAttr: "street" },
                    { keys: ["číslo domu", "house number"], ac: "address-line2", nameAttr: "house_number" },
                    { keys: ["psč", "postal code", "zip"], ac: "postal-code", nameAttr: "postal_code" }
                ];
                function applyAutocomplete() {
                    const doc = window.parent.document;
                    const inputs = doc.querySelectorAll('input[type="text"], input:not([type])');
                    inputs.forEach((inp) => {
                        const aria = (inp.getAttribute("aria-label") || "").toLowerCase();
                        const ph = (inp.getAttribute("placeholder") || "").toLowerCase();
                        const container = inp.closest('[data-testid="stTextInput"]');
                        const lbl = container ? (container.innerText || "").toLowerCase() : "";
                        const hay = aria + " " + ph + " " + lbl;
                        for (const item of mapping) {
                            if (item.keys.some(k => hay.includes(k))) {
                                inp.setAttribute("autocomplete", item.ac);
                                inp.setAttribute("name", item.nameAttr);
                                break;
                            }
                        }
                    });
                }
                applyAutocomplete();
                setTimeout(applyAutocomplete, 300);
                setTimeout(applyAutocomplete, 1000);
            })();
            </script>
            """,
            height=0,
            width=0,
        )
        if st.button(T["submit_btn"], type="primary", use_container_width=True):
            clean_name = customer_name.strip()
            clean_phone = customer_phone.strip()
            clean_email = normalize_email(customer_email)
            clean_city = customer_city.strip()
            clean_street = customer_street.strip()
            clean_house_no = customer_house_no.strip()
            clean_psc = customer_psc.strip()
            clean_address = format_full_address(clean_city, clean_street, clean_house_no, clean_psc)

            if not clean_name:
                st.error(T["missing_required"])
            else:
                now_str = datetime.now().strftime("%H:%M:%S")
                stamp_prefix = datetime.now().strftime("%Y%m%d_%H%M%S")

                for i, item in enumerate(kosik, start=1):
                    order_id = f"{stamp_prefix}_{i:02d}_{uuid.uuid4().hex[:5]}"
                    order_folder = ORDERS_DIR / order_id
                    order_folder.mkdir(parents=True, exist_ok=True)

                    (order_folder / "cropped.png").write_bytes(item["png_bytes"])
                    meta_content = "\n".join([
                        f"name={clean_name}",
                        f"phone={clean_phone}",
                        f"email={clean_email}",
                        f"city={clean_city}",
                        f"street={clean_street}",
                        f"house_no={clean_house_no}",
                        f"psc={clean_psc}",
                        f"address={clean_address}",
                        f"qty={int(item['qty'])}",
                        f"orient={item['orient']}",
                        f"delivery={'pickup' if is_pickup else 'post'}",
                        f"order_total_eur={'individual' if is_pickup else format(calculate_order_total(celkom_ks)['grand_total_eur'], '.2f')}",
                        f"time={now_str}",
                        "printed=false",
                    ])
                    (order_folder / "meta.txt").write_text(meta_content, encoding="utf-8")

                calc_summary = calculate_order_total(celkom_ks)
                suma_str = "Individuálna" if is_pickup else format_eur(calc_summary["grand_total_eur"])
                doprava_str = "Väčší odber" if is_pickup else ("Zadarmo (nad 50,00 €)" if calc_summary["free_shipping"] else format_eur(calc_summary["shipping_eur"]))
                tg_lines = [
                    "🧲 Nová objednávka – Majami studio",
                    f"Čas: {now_str}",
                    f"Zákazník: {clean_name}",
                    f"Počet fotiek: {len(kosik)} | Spolu: {celkom_ks} ks",
                    f"Spôsob prevzatia: {'Väčší odber' if is_pickup else 'Poštou'}",
                    f"Poštovné: {doprava_str}",
                    f"Suma: {suma_str}",
                ]
                if clean_phone:
                    tg_lines.append(f"Telefón: {clean_phone}")
                if clean_email:
                    tg_lines.append(f"E-mail: {clean_email}")
                if clean_address:
                    tg_lines.append(f"Adresa: {clean_address}")

                tg_ok, tg_err = send_telegram_order_notification("\n".join(tg_lines))
                if not tg_ok:
                    st.session_state["tg_last_warning"] = tg_err

                st.session_state["kosik_fotiek"] = []
                st.session_state["pocitadlo_nahratia"] += 1
                st.session_state["rotacia_90"] = 0
                st.session_state["odoslane_od"] = time.time() + 0.2
                st.session_state["odoslane_do"] = time.time() + 3.5
                st.rerun()

    if uploaded_file is None:
        teraz = time.time()
        if st.session_state.get("odoslane_od", 0) <= teraz < st.session_state.get("odoslane_do", 0):
            st.markdown(
                f"""
                <div style="
                    background-color: #21C354;
                    color: white;
                    padding: 14px 16px;
                    border-radius: 8px;
                    font-weight: 600;
                    text-align: center;
                    margin-top: 8px;
                    margin-bottom: 10px;
                ">
                    {T["sent_msg"]}
                </div>
                """,
                unsafe_allow_html=True,
            )
            time.sleep(0.25)
            st.rerun()
        elif teraz < st.session_state.get("odoslane_od", 0):
            time.sleep(0.1)
            st.rerun()
        else:
            st.session_state.pop("odoslane_od", None)
            st.session_state.pop("odoslane_do", None)
    else:
        if st.session_state.get("ukaz_odoslane"):
            st.markdown(
                f"""
                <div style="
                    background-color: #21C354;
                    color: white;
                    padding: 14px 16px;
                    border-radius: 8px;
                    font-weight: 600;
                    text-align: center;
                    margin-top: 8px;
                    margin-bottom: 10px;
                ">
                    {T["sent_msg"]}
                </div>
                """,
                unsafe_allow_html=True,
            )
            st.session_state["ukaz_odoslane"] = False
            time.sleep(3.0)
            st.rerun()
        else:
            st.session_state.pop("faza_odoslania", None)
            st.session_state.pop("odoslane_do", None)

with tab_admin:
    if not st.session_state.get("admin_authenticated"):
        st.markdown("### Prihlásenie pre obsluhu")
        pwd = st.text_input("Zadaj heslo:", type="password", key="admin_pwd_input")
        if st.button("Prihlásiť sa", key="admin_login_btn"):
            if pwd == ADMIN_PASSWORD:
                st.session_state["admin_authenticated"] = True
                st.query_params["admin"] = ADMIN_TOKEN
                st.rerun()
            else:
                st.error("Nesprávne heslo.")
        st.stop()

    if st.button("Odhlásiť sa zo správy", key="admin_logout_btn"):
        st.session_state["admin_authenticated"] = False
        st.query_params.pop("admin", None)
        st.rerun()

    st.subheader("Prijaté fotky a generovanie hárku A4 (5 pozícií)")

    if not any(p.exists() for p in TEMPLATE_PATHS.values()):
        st.error("Chýba súbor šablóny. Vlož súbory šablón (sablona 1.pdf až sablona 5.pdf) do priečinka s aplikáciou.")

    orders = load_orders()
    unprinted = [o for o in orders if not o["printed"]]

    st.write(f"Nezotlačené položky: {len(unprinted)} | Celkom prijatých: {len(orders)}")

    if not orders:
        st.info("Zatiaľ tu nie sú žiadne prijaté fotky.")
    else:
        expanded_slots = []
        name_totals = {}
        for o in unprinted:
            name_totals[o["name"]] = name_totals.get(o["name"], 0) + o["qty"]

        name_seen = {}
        for o in unprinted:
            total_for_name = name_totals[o["name"]]
            for _ in range(o["qty"]):
                seen_idx = name_seen.get(o["name"], 0) + 1
                name_seen[o["name"]] = seen_idx
                label = (
                    f"{o['name']}"
                    if total_for_name == 1
                    else f"{o['name']} ({seen_idx}/{total_for_name})"
                )
                expanded_slots.append({
                    "order_id": o["id"],
                    "label": label,
                    "img_path": o["img_path"],
                    "orient": o["orient"],
                })

        all_for_sheet = expanded_slots

        st.markdown(f"Náhľad všetkých nezotlačených fotiek ({len(all_for_sheet)} ks, po max. 5 na stranu A4):")
        n_items = len(all_for_sheet)
        if n_items > 0:
            for row_start in range(0, n_items, 5):
                row_items = all_for_sheet[row_start : row_start + 5]
                cols = st.columns(len(row_items))
                for i, s in enumerate(row_items):
                    pos_num = row_start + i + 1
                    with cols[i]:
                        st.image(str(s["img_path"]), caption=f"Poz. {pos_num}: {s['label']}", use_container_width=True)

        if all_for_sheet and any(p.exists() for p in TEMPLATE_PATHS.values()):
            if st.button("🖨️ Vygenerovať tlačové PNG (A4 - 300 DPI)", type="primary"):
                png_data, file_name, mime_type = render_multi_page_a4_png(all_for_sheet)
                st.session_state["last_png_data"] = png_data
                st.session_state["last_png_name"] = file_name
                st.session_state["last_png_mime"] = mime_type
                st.session_state["last_png_slots"] = all_for_sheet

        if "last_png_data" in st.session_state:
            st.download_button(
                label="⬇️ Stiahnuť hotový hárok na tlač (PNG / ZIP)",
                data=st.session_state["last_png_data"],
                file_name=st.session_state["last_png_name"],
                mime=st.session_state["last_png_mime"],
                type="primary",
            )
            if st.button("✔️ Označiť tieto položky ako vytlačené"):
                used_ids = {s["order_id"] for s in st.session_state.get("last_png_slots", [])}
                for oid in used_ids:
                    mark_printed(oid, True)
                st.session_state.pop("last_png_data", None)
                st.session_state.pop("last_png_name", None)
                st.session_state.pop("last_png_mime", None)
                st.session_state.pop("last_png_slots", None)
                st.rerun()

        st.divider()
        st.markdown("Zoznam všetkých prijatých objednávok:")

        # Zoskupenie jednotlivých fotiek do objednávok (rovnaký časový prefix YYYYMMDD_HHMMSS + meno zákazníka)
        grouped_orders_map: dict[str, dict] = {}
        for o in orders:
            parts = str(o["id"]).split("_")
            batch_prefix = f"{parts[0]}_{parts[1]}" if len(parts) >= 2 else str(o["id"])
            grp_key = f"{batch_prefix}__{o['name']}"
            if grp_key not in grouped_orders_map:
                grouped_orders_map[grp_key] = {
                    "grp_key": grp_key,
                    "name": o["name"],
                    "phone": o.get("phone", ""),
                    "email": o.get("email", ""),
                    "address": o.get("address", ""),
                    "time": o.get("time", ""),
                    "items": [],
                }
            grouped_orders_map[grp_key]["items"].append(o)

        grouped_orders = list(grouped_orders_map.values())
        selected_printed_item_ids: set[str] = set()
        selected_printed_orders_count = 0
        selected_unprinted_orders_count = 0

        for grp in grouped_orders[:30]:
            grp_items = grp["items"]
            total_grp_pcs = sum(it["qty"] for it in grp_items)
            all_printed = all(it["printed"] for it in grp_items)
            any_printed = any(it["printed"] for it in grp_items)
            status_icon = "🟢" if all_printed else ("🟠" if any_printed else "🟡")

            chk_col, exp_col = st.columns([0.06, 0.94])
            with chk_col:
                is_checked = st.checkbox(
                    f"Vybrať objednávku {grp['name']}",
                    key=f"sel_ord_{grp['grp_key']}",
                    label_visibility="collapsed",
                )
            with exp_col:
                expander_label = f"{status_icon} {grp['name']} ({len(grp_items)} fotiek, {total_grp_pcs} ks)"
                with st.expander(expander_label, expanded=False):
                    details = []
                    if grp.get("phone"):
                        details.append(f"📞 {grp['phone']}")
                    if grp.get("email"):
                        details.append(f"✉️ {grp['email']}")
                    if grp.get("address"):
                        details.append(f"📦 {grp['address']}")
                    if grp.get("time"):
                        details.append(f"🕒 {grp['time']}")
                    if details:
                        st.caption(" | ".join(details))

                    for it in grp_items:
                        ic1, ic2, ic3, ic4 = st.columns([1, 3, 2, 2])
                        with ic1:
                            st.image(str(it["img_path"]), width=64)
                        with ic2:
                            st.markdown(f"**{it['qty']} ks** ({'na výšku' if it['orient'] == 'portrait' else 'na šírku'})")
                        with ic3:
                            st.write("🟢 Vytlačené" if it["printed"] else "🟡 Čaká na tlač")
                        with ic4:
                            if it["printed"]:
                                if st.button("Vrátiť do tlače", key=f"re_{it['id']}"):
                                    mark_printed(it["id"], False)
                                    st.rerun()

            if is_checked:
                printed_in_grp = [str(it["id"]) for it in grp_items if it["printed"]]
                if printed_in_grp:
                    selected_printed_item_ids.update(printed_in_grp)
                    selected_printed_orders_count += 1
                if not all_printed:
                    selected_unprinted_orders_count += 1

        st.divider()
        st.markdown("### Zálohovanie prijatých fotiek")
        st.divider()
        st.markdown("### Čistenie už vytlačených objednávok")

        printed_orders = [o for o in orders if o.get("printed")]
        st.write(f"Zaškrtnuté vytlačené objednávky na vymazanie: **{selected_printed_orders_count}** (položiek: {len(selected_printed_item_ids)})")
        if selected_unprinted_orders_count > 0:
            st.caption("Poznámka: Nevytlačené položky sa nevymažú – vymažú sa len už vytlačené.")

        def _run_delete_selected_printed():
            removed_cnt = delete_printed_orders(printed_orders, allowed_ids=selected_printed_item_ids)
            st.session_state["deleted_printed_count"] = removed_cnt
            st.session_state["confirm_delete_printed"] = False
            for grp in grouped_orders[:30]:
                k = f"sel_ord_{grp['grp_key']}"
                if k in st.session_state:
                    st.session_state[k] = False

        if st.session_state.get("deleted_printed_count"):
            st.success(f"Vymazaných {st.session_state.pop('deleted_printed_count')} už vytlačených položiek zo zaškrtnutých objednávok.")

        if selected_printed_item_ids:
            confirm_delete = st.checkbox(
                "Potvrdzujem, že mám zálohu a chcem zmazať len zaškrtnuté vytlačené objednávky",
                key="confirm_delete_printed",
            )
            st.button(
                "🗑️ Vymazať zaškrtnuté vytlačené objednávky",
                disabled=not confirm_delete,
                on_click=_run_delete_selected_printed,
            )
        else:
            st.caption("Zaškrtni okienko pri vytlačenej objednávke v zozname vyššie, ktorú chceš vymazať.")

        if st.button("💾 Vytvoriť zálohu všetkých objednávok (.zip)"):
            zip_path, count_folders = create_orders_backup_zip()
            if count_folders == 0:
                st.warning("Nie sú tu zatiaľ žiadne priečinky objednávok na zálohovanie.")
            else:
                st.session_state["last_backup_path"] = str(zip_path)
                st.session_state["last_backup_count"] = count_folders
                st.success(f"Záloha vytvorená ({count_folders} objednávok): {zip_path.name}")

        if "last_backup_path" in st.session_state and Path(st.session_state["last_backup_path"]).exists():
            backup_file = Path(st.session_state["last_backup_path"])
            st.download_button(
                label=f"⬇️ Stiahnuť zálohu ({backup_file.name})",
                data=backup_file.read_bytes(),
                file_name=backup_file.name,
                mime="application/zip",
            )

        st.divider()
        st.markdown("### QR kód pre mobilné nahrávanie")

        qr_url = st.text_input(
            "Zadaj adresu (URL), na ktorú má QR kód viesť:",
            value="",
            placeholder="napr. https://tvoja-appka.streamlit.app",
            key="qr_target_url",
        )

        if qr_url.strip():
            qr_bytes = make_qr_png_bytes(qr_url)
            st.image(qr_bytes, caption=qr_url.strip(), width=240)
            st.download_button(
                label="⬇️ Stiahnuť QR kód (.png)",
                data=qr_bytes,
                file_name="qr_kod_fotky.png",
                mime="image/png",
            )
