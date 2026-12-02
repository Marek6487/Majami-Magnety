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


import base64 as _b64_pay
import lzma as _lzma_pay
import struct as _struct_pay
import zlib as _zlib_pay


import unicodedata as _ud_pay


def _strip_accents_pay(text: str) -> str:
    nfkd = _ud_pay.normalize("NFKD", str(text))
    return "".join(ch for ch in nfkd if not _ud_pay.combining(ch))


def get_payment_config() -> tuple[str, str, str]:
    iban = "SK1175000000004034457410"
    beneficiary = "Majami Laser s.r.o."
    bic = ""
    try:
        if "PAYMENT_IBAN" in st.secrets and str(st.secrets["PAYMENT_IBAN"]).strip():
            iban = str(st.secrets["PAYMENT_IBAN"]).strip()
        if "PAYMENT_BENEFICIARY" in st.secrets and str(st.secrets["PAYMENT_BENEFICIARY"]).strip():
            beneficiary = str(st.secrets["PAYMENT_BENEFICIARY"]).strip()
        if "PAYMENT_BIC" in st.secrets and str(st.secrets["PAYMENT_BIC"]).strip():
            bic = str(st.secrets["PAYMENT_BIC"]).strip()
    except Exception:
        pass
    if os.environ.get("PAYMENT_IBAN", "").strip():
        iban = os.environ.get("PAYMENT_IBAN", "").strip()
    if os.environ.get("PAYMENT_BENEFICIARY", "").strip():
        beneficiary = os.environ.get("PAYMENT_BENEFICIARY", "").strip()
    if os.environ.get("PAYMENT_BIC", "").strip():
        bic = os.environ.get("PAYMENT_BIC", "").strip()
    return iban.replace(" ", "").upper(), beneficiary, bic.replace(" ", "").upper()


def build_pay_by_square_payload(
    iban: str,
    amount_eur: float,
    vs: str = "",
    note: str = "",
    beneficiary: str = "",
    bic: str = "",
) -> str:
    clean_iban = iban.replace(" ", "").upper()
    amt_str = f"{float(amount_eur):.2f}"
    clean_vs = re.sub(r"\D", "", str(vs))[:10]
    clean_note = _strip_accents_pay(str(note)).strip()[:140]
    clean_ben = _strip_accents_pay(str(beneficiary)).strip()[:70]
    clean_bic = bic.replace(" ", "").upper()[:11]

    # PAY by square 1.1 špecifikácia (19 polí / 18 tabulátorov)
    fields = [
        "",          # 0: InvoiceId
        "1",         # 1: PaymentsCount
        "1",         # 2: PaymentOptions (1 = paymentorder)
        amt_str,     # 3: Amount
        "EUR",       # 4: CurrencyCode
        "",          # 5: PaymentDueDate
        clean_vs,    # 6: VariableSymbol
        "",          # 7: ConstantSymbol
        "",          # 8: SpecificSymbol
        "",          # 9: OriginatorsReferenceInformation
        clean_note,  # 10: PaymentNote
        "1",         # 11: BankAccountsCount
        clean_iban,  # 12: IBAN
        clean_bic,   # 13: BIC
        "0",         # 14: StandingOrderExt
        "0",         # 15: DirectDebitExt
        clean_ben,   # 16: BeneficiaryName
        "",          # 17: BeneficiaryAddressLine1
        "",          # 18: BeneficiaryAddressLine2
    ]
    payload = "\t".join(fields).encode("utf-8")
    crc = _zlib_pay.crc32(payload) & 0xFFFFFFFF
    data_with_crc = _struct_pay.pack("<I", crc) + payload
    comp = _lzma_pay.compress(
        data_with_crc,
        format=_lzma_pay.FORMAT_ALONE,
        filters=[{"id": _lzma_pay.FILTER_LZMA1, "dict_size": 131072, "lc": 3, "lp": 0, "pb": 2}],
    )
    # Hlavička PAY by square: 2 bajty (0x00, 0x00) + 2 bajty dĺžka nekomprimovaných dát v LITTLE-ENDIAN (<H) + LZMA dáta
    raw_frame = b"\x00\x00" + _struct_pay.pack("<H", len(data_with_crc)) + comp[13:]
    b32hex_trans = bytes.maketrans(b"ABCDEFGHIJKLMNOPQRSTUVWXYZ234567", b"0123456789ABCDEFGHIJKLMNOPQRSTUV")
    return _b64_pay.b32encode(raw_frame).translate(b32hex_trans).decode("ascii").rstrip("=")


def make_pay_qr_bytes(payload_str: str) -> bytes:
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=4,
    )
    qr.add_data(payload_str)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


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

def _geocode_location_osm(query_text: str) -> tuple[float, float, str] | None:
    q = query_text.strip()
    if not q:
        return None
    search_q = q if "slovakia" in q.lower() or "slovensko" in q.lower() else f"{q}, Slovensko"
    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode({
        "q": search_q,
        "format": "json",
        "limit": 1,
        "countrycodes": "sk",
    })
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "MajamiStudioOrderApp/1.0 (contact@majamistudio.sk)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            import json as _json_mod
            data = _json_mod.loads(resp.read().decode("utf-8"))
            if data:
                return float(data[0]["lat"]), float(data[0]["lon"]), str(data[0].get("display_name", q))
    except Exception:
        pass
    return None


def _fetch_packeta_points_osm(lat: float, lon: float, radius_m: int = 12000) -> list[dict]:
    import json as _json_mod
    import math as _math_mod

    overpass_query = f"""
    [out:json][timeout:12];
    (
      node["parcel_locker"="yes"](around:{radius_m},{lat},{lon});
      node["amenity"="parcel_locker"](around:{radius_m},{lat},{lon});
      node["brand"~"Packeta|Zásielkovňa|Z-BOX",i](around:{radius_m},{lat},{lon});
      node["operator"~"Packeta|Zásielkovňa|Z-BOX",i](around:{radius_m},{lat},{lon});
      way["parcel_locker"="yes"](around:{radius_m},{lat},{lon});
      way["amenity"="parcel_locker"](around:{radius_m},{lat},{lon});
      way["brand"~"Packeta|Zásielkovňa|Z-BOX",i](around:{radius_m},{lat},{lon});
      way["operator"~"Packeta|Zásielkovňa|Z-BOX",i](around:{radius_m},{lat},{lon});
    );
    out center 100;
    """
    overpass_endpoints = [
        "https://overpass-api.de/api/interpreter",
        "https://overpass.kumi.systems/api/interpreter",
        "https://overpass.openstreetmap.ru/api/interpreter",
    ]
    points: list[dict] = []
    seen_coords: set[tuple[float, float]] = set()

    for ep in overpass_endpoints:
        try:
            req = urllib.request.Request(
                ep,
                data=urllib.parse.urlencode({"data": overpass_query}).encode("utf-8"),
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "User-Agent": "MajamiStudioOrderApp/1.0 (contact@majamistudio.sk)",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                payload = _json_mod.loads(resp.read().decode("utf-8"))
                for el in payload.get("elements", []):
                    elat = el.get("lat")
                    elon = el.get("lon")
                    if elat is None or elon is None:
                        center = el.get("center") or {}
                        elat = center.get("lat")
                        elon = center.get("lon")
                    if elat is None or elon is None:
                        continue
                    coord_key = (round(float(elat), 5), round(float(elon), 5))
                    if coord_key in seen_coords:
                        continue
                    seen_coords.add(coord_key)

                    tags = el.get("tags") or {}
                    raw_name = (
                        tags.get("name")
                        or tags.get("brand")
                        or tags.get("operator")
                        or "Packeta / Z-BOX"
                    )
                    if "z-box" not in str(raw_name).lower() and "packeta" not in str(raw_name).lower() and "zásielkovňa" not in str(raw_name).lower():
                        display_name = f"Z-BOX / Výdajné miesto – {raw_name}"
                    else:
                        display_name = str(raw_name)

                    street = tags.get("addr:street", "")
                    housenr = tags.get("addr:housenumber", "")
                    city = tags.get("addr:city", "")
                    postcode = tags.get("addr:postcode", "")
                    addr_parts = [p for p in [f"{street} {housenr}".strip(), f"{postcode} {city}".strip()] if p]
                    addr_str = ", ".join(addr_parts)
                    full_label = f"{display_name} ({addr_str})" if addr_str else display_name

                    points.append({
                        "name": full_label,
                        "lat": float(elat),
                        "lon": float(elon),
                    })
            if points:
                break
        except Exception:
            continue

    # Ak Overpass nevrátil body (napr. časový limit alebo preťažený server), skúsime Nominatim hľadanie Z-BOX / Packeta v okolí
    if not points:
        delta = radius_m / 111000.0
        cos_lat = max(0.2, abs(_math_mod.cos(_math_mod.radians(lat))))
        dlon = delta / cos_lat
        viewbox = f"{lon - dlon},{lat - delta},{lon + dlon},{lat + delta}"
        for q_term in ["Z-BOX", "Packeta", "Zásielkovňa"]:
            try:
                nom_url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode({
                    "q": q_term,
                    "format": "json",
                    "limit": 25,
                    "bounded": 1,
                    "viewbox": viewbox,
                    "countrycodes": "sk",
                })
                nom_req = urllib.request.Request(
                    nom_url,
                    headers={"User-Agent": "MajamiStudioOrderApp/1.0 (contact@majamistudio.sk)"},
                )
                with urllib.request.urlopen(nom_req, timeout=7) as resp:
                    items = _json_mod.loads(resp.read().decode("utf-8"))
                    for it in items:
                        plat = float(it["lat"])
                        plon = float(it["lon"])
                        ckey = (round(plat, 5), round(plon, 5))
                        if ckey in seen_coords:
                            continue
                        seen_coords.add(ckey)
                        disp = str(it.get("display_name") or q_term)
                        short_name = disp.split(",")[0].strip() if disp else q_term
                        points.append({
                            "name": f"{short_name} ({disp[:75]})",
                            "lat": plat,
                            "lon": plon,
                        })
            except Exception:
                continue

    return points


def _render_packeta_leaflet_map(center_lat: float, center_lon: float, points: list[dict], height: int = 330) -> None:
    import json as _json_mod
    pts_json = _json_mod.dumps(points, ensure_ascii=False)
    html_code = f"""
    <!DOCTYPE html>
    <html>
    <head>
      <meta charset="utf-8" />
      <meta name="viewport" content="width=device-width, initial-scale=1.0" />
      <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
      <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
      <style>
        html, body, #map {{ margin: 0; padding: 0; width: 100%; height: 100%; border-radius: 10px; }}
        .packeta-bar {{
          position: absolute; bottom: 8px; left: 8px; right: 8px; z-index: 1000;
          background: rgba(17, 24, 39, 0.90); color: #fff; padding: 7px 11px;
          border-radius: 8px; font-family: sans-serif; font-size: 12.5px;
          display: flex; align-items: center; justify-content: space-between; gap: 8px;
        }}
        .packeta-copy-btn {{
          background: #22c55e; color: #052e16; border: none; border-radius: 6px;
          padding: 4px 9px; font-weight: 700; cursor: pointer; font-size: 12px;
        }}
      </style>
    </head>
    <body>
      <div id="map"></div>
      <div class="packeta-bar">
        <span id="picked-info">Kliknite na Z-BOX / bod na mape pre výber</span>
        <button class="packeta-copy-btn" id="copy-picked-btn" type="button">Kopírovať výber</button>
      </div>
      <script>
        const map = L.map('map').setView([{center_lat}, {center_lon}], 13);
        L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
          maxZoom: 19,
          attribution: '&copy; OpenStreetMap'
        }}).addTo(map);

        const points = {pts_json};
        let selectedPointName = "";

        function selectPoint(name) {{
          selectedPointName = name;
          document.getElementById('picked-info').innerText = "Vybrané: " + name;
          try {{
            const parentDoc = window.parent.document;
            const inputs = parentDoc.querySelectorAll('input[type="text"], input:not([type])');
            for (const inp of inputs) {{
              const ph = (inp.getAttribute('placeholder') || '').toLowerCase();
              const aria = (inp.getAttribute('aria-label') || '').toLowerCase();
              if (ph.includes('z-box') || aria.includes('z-box') || ph.includes('packeta') || aria.includes('packeta')) {{
                const nativeInputValueSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                nativeInputValueSetter.call(inp, name);
                inp.dispatchEvent(new Event('input', {{ bubbles: true }}));
                inp.dispatchEvent(new Event('change', {{ bubbles: true }}));
                break;
              }}
            }}
          }} catch (e) {{}}
        }}

        points.forEach((pt) => {{
          const marker = L.circleMarker([pt.lat, pt.lon], {{
            radius: 9,
            fillColor: '#e11d48',
            color: '#ffffff',
            weight: 2,
            opacity: 1,
            fillOpacity: 0.92
          }}).addTo(map);
          marker.bindPopup("<b>" + pt.name + "</b><br><small>Kliknutím vyberiete toto miesto</small>");
          marker.on('click', () => {{
            marker.openPopup();
            selectPoint(pt.name);
          }});
        }});

        map.on('click', (e) => {{
          const lat = e.latlng.lat.toFixed(5);
          const lon = e.latlng.lng.toFixed(5);
          selectPoint("Bod na mape (" + lat + ", " + lon + ")");
        }});

        document.getElementById('copy-picked-btn').addEventListener('click', () => {{
          if (!selectedPointName) return;
          if (navigator.clipboard && navigator.clipboard.writeText) {{
            navigator.clipboard.writeText(selectedPointName).catch(() => {{}});
          }}
          document.getElementById('picked-info').innerText = "Skopírované – vložte do poľa nižšie: " + selectedPointName;
        }});
      </script>
    </body>
    </html>
    """
    components.html(html_code, height=height)


# --- CENÍK A POŠTOVNÉ ---
SHIPPING_COST_EUR = 3.50
FREE_SHIPPING_THRESHOLD_QTY = 5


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
    free_shipping = total_qty >= FREE_SHIPPING_THRESHOLD_QTY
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
        ship_line = "<strong>Shipping:</strong> €3.50 (CHRISTMAS PROMO: free from 5 pcs until Christmas)<br><strong>Larger orders:</strong> individual price"
        hdr_qty, hdr_price = "Quantity", "Price"
    else:
        rows = [
            ("1 ks", "3,50 €"),
            ("od 3 ks", "10,00 € / 3,33 € / ks"),
            ("od 5 ks", "15,00 € / 3,00 € / ks"),
            ("od 10 ks", "25,00 € / 2,50 € / ks"),
            ("od 40 ks", "80,00 € / 2,00 € / ks"),
        ]
        ship_line = "<strong>Poštovné:</strong> 3,50 € (VIANOČNÁ AKCIA: od 5 ks zadarmo – platí do Vianoc)<br><strong>Väčší odber:</strong> cena individuálna"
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
    page_title="Majami studio",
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
        "price_list_items": "• 1 ks = 3,50 €  |  • 3 ks = 10,00 €  |  • 5 ks = 15,00 €  |  • 10 ks = 25,00 €  |  • 40 ks = 80,00 €\n• Poštovné: 3,50 € (VIANOČNÁ AKCIA: už od 5 ks poštovné zadarmo – poštou alebo Packetou na výdajné miesto, platí len do Vianoc)",
        "summary_header": "**Celková suma objednávky:**",
        "summary_magnets": "Magnetky ({pcs} ks)",
        "delivery_label": "Spôsob prevzatia",
        "delivery_post": "Poštou (3,50 €, VIANOČNÁ AKCIA do Vianoc: od 5 ks zadarmo)",
        "delivery_packeta": "Packeta / Z-BOX (3,50 €, VIANOČNÁ AKCIA do Vianoc: od 5 ks zadarmo)",
        "delivery_pickup": "Osobný odber (0,00 €)",
        "packeta_header": "**Výber Z-BOXu / výdajného miesta Packeta na mape:**",
        "packeta_search_label": "Vyhľadať mesto, obec alebo PSČ na mape",
        "packeta_search_ph": "napr. Topoľčany, Nitra, Preseľany alebo 956 12",
        "packeta_search_btn": "🔍 Načítať body na mape",
        "packeta_selected_label": "Vybraný Z-BOX / výdajné miesto Packeta",
        "packeta_selected_ph": "Kliknite na bod na mape alebo vpíšte názov a adresu Z-BOXu (napr. Z-BOX Topoľčany, Krušovská)",
        "packeta_banner": "📦 Zvolili ste dopravu Packeta / Z-BOX (3,50 €, VIANOČNÁ AKCIA: už od 5 ks zadarmo – platí len do Vianoc).",
        "summary_shipping": "Poštovné",
        "summary_free_shipping": "Zadarmo (vianočná akcia od 5 ks)",
        "summary_individual": "Individuálna",
        "summary_total": "Výsledná suma na úhradu",
        "free_shipping_banner": "🎄 VIANOČNÁ AKCIA (platí len do Vianoc): Máte v objednávke aspoň 5 ks magnetiek – poštovné (poštou alebo Packetou na výdajné miesto) máte ZADARMO!",
        "pickup_banner": "🤝 Zvolili ste osobný odber – poštovné sa nepripočítava (0,00 €).",
        "contact_header": "**Údaje pre odoslanie a kontakt:**",
        "name_label": "Meno a priezvisko *",
        "name_ph": "napr. Ján Novák",
        "phone_label": "Telefónne číslo",
        "phone_ph": "napr. 0900 123 456",
        "email_label": "E-mail",
        "email_ph": "napr. jan.novak@email.sk",
        "invoice_info": "📄 Faktúra vám príde na e-mail. Objednávku môžete uhradiť ihneď po odoslaní cez QR kód alebo bankovým prevodom.",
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
        "price_list_items": "• 1 pc = €3.50  |  • 3 pcs = €10.00  |  • 5 pcs = €15.00  |  • 10 pcs = €25.00  |  • 40 pcs = €80.00\n• Shipping: €3.50 (CHRISTMAS PROMO: free shipping from 5 pcs – Post or Packeta pickup point, valid until Christmas only)",
        "summary_header": "**Order Total Summary:**",
        "summary_magnets": "Magnets ({pcs} pcs)",
        "delivery_label": "Delivery method",
        "delivery_post": "Post (€3.50, CHRISTMAS PROMO until Christmas: free from 5 pcs)",
        "delivery_packeta": "Packeta / Z-BOX (€3.50, CHRISTMAS PROMO until Christmas: free from 5 pcs)",
        "delivery_pickup": "Personal pickup (€0.00)",
        "packeta_header": "**Select Packeta Z-BOX / pickup point on the map:**",
        "packeta_search_label": "Search city, town, or postal code on the map",
        "packeta_search_ph": "e.g. Topoľčany, Nitra, Preseľany or 956 12",
        "packeta_search_btn": "🔍 Load points on map",
        "packeta_selected_label": "Selected Packeta Z-BOX / pickup point",
        "packeta_selected_ph": "Click a pin on the map or enter the Z-BOX name and address",
        "packeta_banner": "📦 You selected Packeta / Z-BOX delivery (€3.50, CHRISTMAS PROMO: free from 5 pcs – valid until Christmas only).",
        "summary_shipping": "Shipping",
        "summary_free_shipping": "Free (Christmas 5+ pcs promo)",
        "summary_individual": "Individual",
        "summary_total": "Total to pay",
        "free_shipping_banner": "🎄 CHRISTMAS PROMO (valid until Christmas only): You ordered 5 or more magnets – shipping (Post or Packeta pickup point) is FREE!",
        "pickup_banner": "🤝 You selected personal pickup – no shipping fee is added (€0.00).",
        "contact_header": "**Shipping & contact details:**",
        "name_label": "Full name *",
        "name_ph": "e.g. John Smith",
        "phone_label": "Phone number",
        "phone_ph": "e.g. +421 900 123 456",
        "email_label": "E-mail",
        "email_ph": "e.g. john@email.com",
        "invoice_info": "📄 Your invoice will be sent by e-mail. You can pay immediately after submitting via QR code or bank transfer.",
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
    delivery_sk = (
        "Osobný odber"
        if delivery_raw == "pickup"
        else ("Packeta / Z-BOX" if delivery_raw == "packeta" else ("Poštou" if delivery_raw == "post" else delivery_raw))
    )
    packeta_val = meta.get("packeta_point", "")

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

    vs_val = meta.get("vs", "")
    rows = [
        ("Variabilný symbol (VS)", vs_val),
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
        ("Packeta Z-BOX / výdajné miesto", packeta_val),
        ("Celková suma objednávky", total_sk),
        ("Čas objednávky", meta.get("time", "")),
        ("Vytlačené", printed_sk),
    ]
    return "\n".join(f"{label}: {val}" for label, val in rows if val != "")


def _derive_vs_from_folder(folder_name: str) -> str:
    parts = folder_name.split("_")
    if len(parts) >= 2 and len(parts[0]) == 8 and len(parts[1]) >= 4:
        return f"{parts[0][2:]}{parts[1][:4]}"[:10]
    return ""


def create_orders_backup_zip() -> tuple[Path, int]:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_path = BACKUP_DIR / f"zaloha_magnetky_{timestamp}.zip"

    order_folders = sorted([p for p in ORDERS_DIR.iterdir() if p.is_dir()])

    customer_batches: dict[str, set[str]] = {}
    folder_info: list[tuple[Path, str, str, str]] = []
    for folder in order_folders:
        meta_file = folder / "meta.txt"
        cust_name = "Zákazník"
        vs_code = ""
        if meta_file.exists():
            for line in meta_file.read_text(encoding="utf-8").splitlines():
                if line.startswith("name="):
                    cust_name = line.split("=", 1)[1].strip() or "Zákazník"
                elif line.startswith("vs="):
                    vs_code = line.split("=", 1)[1].strip()
        if not vs_code:
            vs_code = _derive_vs_from_folder(folder.name)
        parts = folder.name.split("_")
        batch_id = f"{parts[0]}_{parts[1]}" if len(parts) >= 2 else folder.name
        customer_batches.setdefault(cust_name, set()).add(batch_id)
        folder_info.append((folder, cust_name, batch_id, vs_code))

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for folder, cust_name, batch_id, vs_code in folder_info:
            safe_cust = _sanitize_zip_folder_name(cust_name)
            vs_suffix = f" - VS {vs_code}" if vs_code else ""
            if len(customer_batches.get(cust_name, set())) > 1:
                parts = batch_id.split("_")
                if len(parts) == 2 and len(parts[0]) == 8 and len(parts[1]) == 6:
                    pretty_dt = f"{parts[0][6:8]}.{parts[0][4:6]}.{parts[0][0:4]} {parts[1][0:2]}-{parts[1][2:4]}"
                    top_folder = f"{safe_cust}{vs_suffix} ({pretty_dt})"
                else:
                    top_folder = f"{safe_cust}{vs_suffix} ({batch_id})"
            else:
                top_folder = f"{safe_cust}{vs_suffix}"

            inner_folder = f"VS_{vs_code}_{folder.name}" if vs_code else folder.name

            for file_path in sorted(folder.rglob("*")):
                if file_path.is_file():
                    rel = file_path.relative_to(folder)
                    if rel.name == "meta.txt":
                        raw_meta = file_path.read_text(encoding="utf-8")
                        if vs_code and "vs=" not in raw_meta:
                            raw_meta = f"vs={vs_code}\n" + raw_meta
                        sk_meta_text = _format_slovak_meta(raw_meta)
                        arcname = f"{top_folder}/{inner_folder}/udaje_objednavky.txt"
                        zf.writestr(arcname, sk_meta_text.encode("utf-8"))
                    else:
                        arcname = f"{top_folder}/{inner_folder}/{rel.as_posix()}"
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
                    "vs": meta.get("vs", "") or _derive_vs_from_folder(folder.name),
                    "phone": meta.get("phone", ""),
                    "email": meta.get("email", ""),
                    "city": city,
                    "street": street,
                    "house_no": house_no,
                    "psc": psc,
                    "address": full_addr,
                    "qty": int(meta.get("qty", "1")),
                    "orient": meta.get("orient", "portrait"),
                    "delivery": meta.get("delivery", "post"),
                    "packeta_point": meta.get("packeta_point", ""),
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


# --- PREPÍNAČ JAZYKA A HORNÁ LIŠTA ---
import base64 as _hdr_b64_mod

if "lang" not in st.session_state:
    st.session_state["lang"] = "sk"

# Jeden horný riadok: vľavo logo + fotky nalepené jedna na druhú (od 2 cm od loga po 2 cm od SK), vpravo hore SK / EN
col_head_main, col_head_lang = st.columns([8.4, 1.6])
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

with col_head_main:
    _logo_png = BASE_DIR / "logo_majami_studio.png"
    _logo_jpg = BASE_DIR / "logo_majami_studio.jpg"
    _chosen_logo = _logo_png if _logo_png.exists() else _logo_jpg
    if _chosen_logo.exists():
        _lb64 = _hdr_b64_mod.b64encode(_chosen_logo.read_bytes()).decode("ascii")
        _lmime = "image/png" if _chosen_logo.suffix.lower() == ".png" else "image/jpeg"
        _logo_block_html = (
            f'<img src="data:{_lmime};base64,{_lb64}" alt="Majami studio" class="majami-logo-img" />'
            f'<div class="majami-app-subtitle">{T["app_subtitle"]}</div>'
        )
    else:
        _logo_block_html = (
            f'<h3 style="margin-bottom:2px;">Majami studio</h3>'
            f'<div class="majami-app-subtitle">{T["app_subtitle"]}</div>'
        )

    _photo_tags = []
    for _idx_p, _p_name in enumerate(["header_foto_1.png", "header_foto_2.png", "header_foto_3.png", "header_foto_4.png"], start=1):
        _p_file = BASE_DIR / _p_name
        if _p_file.exists():
            _pb64 = _hdr_b64_mod.b64encode(_p_file.read_bytes()).decode("ascii")
            _photo_tags.append(
                f'<img src="data:image/png;base64,{_pb64}" alt="Magnetky {_idx_p}" class="majami-merged-strip-img" />'
            )
    _photos_row_html = "".join(_photo_tags)

    st.markdown(
        f"""
        <style>
        .majami-top-bar {{
            display: flex;
            align-items: center;
            justify-content: flex-start;
            width: 100%;
            margin-bottom: 4px;
        }}
        .majami-brand-box {{
            flex: 0 0 auto;
        }}
        .majami-logo-img {{
            width: 230px;
            max-width: 100%;
            height: auto;
            display: block;
            margin-bottom: 2px;
        }}
        .majami-app-subtitle {{
            font-size: 1.02rem;
            font-weight: 500;
            margin-top: -2px;
        }}
        .majami-merged-strip {{
            display: none;
        }}
        @media (min-width: 769px) {{
            .majami-merged-strip {{
                display: inline-flex;
                align-items: stretch;
                gap: 0px;
                margin-left: 2cm;
                margin-right: 2cm;
                height: 118px;
                border-radius: 12px;
                overflow: hidden;
                box-shadow: 0 3px 10px rgba(0, 0, 0, 0.15);
                background: #f3f4f6;
            }}
            .majami-merged-strip-img {{
                height: 100%;
                width: auto;
                max-width: none;
                object-fit: contain;
                display: block;
                margin: 0;
                padding: 0;
                border: none;
                border-radius: 0;
            }}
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
        <div class="majami-top-bar">
            <div class="majami-brand-box">
                {_logo_block_html}
            </div>
            <div class="majami-merged-strip">
                {_photos_row_html}
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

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

    st.markdown(
        """
        <style>
        div[data-testid="stHorizontalBlock"]:has(.majami-qty-marker) > div:first-child div[data-testid="stNumberInput"] {
            width: 195px !important;
            max-width: 195px !important;
        }
        div[data-testid="stHorizontalBlock"]:has(.majami-uploader-marker) > div:first-child {
            max-width: 460px !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    col_qty, _ = st.columns([1, 3])
    with col_qty:
        st.markdown('<div class="majami-qty-marker"></div>', unsafe_allow_html=True)
        qty = st.number_input(
            T["qty_label"],
            min_value=1,
            max_value=100,
            value=1,
            step=1,
            key=f"qty_{st.session_state['pocitadlo_nahratia']}",
        )

    col_up, _ = st.columns([1.15, 1.85])
    with col_up:
        st.markdown('<div class="majami-uploader-marker"></div>', unsafe_allow_html=True)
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

        st.markdown(T["step1_title"])
        orient = st.radio(
            T["orient_label"],
            options=["portrait", "landscape"],
            format_func=lambda x: T["orient_portrait"] if x == "portrait" else T["orient_landscape"],
            horizontal=True,
            key=f"orient_{st.session_state['pocitadlo_nahratia']}",
        )

        aspect = (69, 94) if orient == "portrait" else (94, 69)

        # Výpočet predvoleného vycentrovaného rámika (default_coords)
        pw, ph = preview_img.size
        target_ratio = aspect[0] / aspect[1]
        if (pw / ph) > target_ratio:
            def_h = ph
            def_w = int(round(def_h * target_ratio))
        else:
            def_w = pw
            def_h = int(round(def_w / target_ratio))

        # Ovládanie veľkosti (zoomu) a polohy rámika posuvníkmi len na mobile (na desktope sa skryjú)
        st.markdown(
            """
            <style>
            @media (min-width: 769px) {
                div[data-testid="stHorizontalBlock"]:has(.majami-mobile-zoom-marker),
                div[data-testid="stHorizontalBlock"]:has(.majami-mobile-pan-marker) {
                    display: none !important;
                }
            }
            </style>
            """,
            unsafe_allow_html=True,
        )
        col_zf, _ = st.columns([1, 1])
        with col_zf:
            st.markdown('<div class="majami-mobile-zoom-marker"></div>', unsafe_allow_html=True)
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
            st.markdown('<div class="majami-mobile-pan-marker"></div>', unsafe_allow_html=True)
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

        # Úprava jasu a kontrastu zabalená v rozbaľovacom paneli pod náhľadom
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

        if brightness != 1.0:
            cropped_raw = ImageEnhance.Brightness(cropped_raw).enhance(brightness)
        if contrast != 1.0:
            cropped_raw = ImageEnhance.Contrast(cropped_raw).enhance(contrast)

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

        st.markdown(
            """
            <style>
            .majami-cart-thumb {
                width: 100%;
                height: auto;
                display: block;
                margin: 0 auto 6px auto;
                border-radius: 8px;
            }
            @media (max-width: 768px) {
                /* Zobrazí položky košíka 3 vedľa seba aj s kolónkami pod fotkou */
                div[data-testid="stHorizontalBlock"]:has(.majami-cart-item-marker) {
                    display: grid !important;
                    grid-template-columns: repeat(3, minmax(0, 1fr)) !important;
                    gap: 8px !important;
                    align-items: start !important;
                }
                div[data-testid="stHorizontalBlock"]:has(.majami-cart-item-marker) > div[data-testid="column"],
                div[data-testid="stHorizontalBlock"]:has(.majami-cart-item-marker) > div[data-testid="stColumn"] {
                    width: 100% !important;
                    min-width: 0 !important;
                    max-width: 100% !important;
                    flex: none !important;
                }
                /* Skryje prázdne doplnkové stĺpce v riadku */
                div[data-testid="stHorizontalBlock"]:has(.majami-cart-item-marker) > div:not(:has(.majami-cart-item-marker)) {
                    display: none !important;
                }
                .majami-cart-thumb {
                    width: 100% !important;
                    max-width: 100% !important;
                    margin-bottom: 4px !important;
                    border-radius: 6px !important;
                }
                /* Zmenší kolónku počtu kusov a tlačidlo Odobrať, aby sadli pod 1/3 šírky */
                div[data-testid="stHorizontalBlock"]:has(.majami-cart-item-marker) div[data-testid="stNumberInput"] input {
                    padding: 2px 4px !important;
                    font-size: 0.82rem !important;
                    min-height: 28px !important;
                    height: 28px !important;
                    text-align: center !important;
                }
                div[data-testid="stHorizontalBlock"]:has(.majami-cart-item-marker) div[data-testid="stNumberInput"] button {
                    padding: 0 5px !important;
                    min-height: 28px !important;
                    height: 28px !important;
                    width: 24px !important;
                }
                div[data-testid="stHorizontalBlock"]:has(.majami-cart-item-marker) div[data-testid="stButton"] button {
                    padding: 3px 4px !important;
                    font-size: 0.75rem !important;
                    min-height: 28px !important;
                    height: auto !important;
                    line-height: 1.15 !important;
                }
            }
            </style>
            """,
            unsafe_allow_html=True,
        )

        remove_uid = None
        qty_changed = False
        cols_per_row = 5
        for start_i in range(0, len(kosik), cols_per_row):
            row_items = kosik[start_i : start_i + cols_per_row]
            cols = st.columns(cols_per_row)
            for idx_in_row, item in enumerate(row_items):
                with cols[idx_in_row]:
                    _cart_b64 = _hdr_b64_mod.b64encode(item["png_bytes"]).decode("ascii")
                    st.markdown(
                        f'<div class="majami-cart-item-marker"></div>'
                        f'<img src="data:image/png;base64,{_cart_b64}" alt="Magnetka" class="majami-cart-thumb" />',
                        unsafe_allow_html=True,
                    )
                    new_item_qty = st.number_input(
                        T["pcs_unit"],
                        min_value=1,
                        max_value=100,
                        value=int(item["qty"]),
                        step=1,
                        key=f"cart_qty_{item['uid']}",
                        label_visibility="collapsed",
                    )
                    if int(new_item_qty) != int(item["qty"]):
                        item["qty"] = int(new_item_qty)
                        qty_changed = True
                    if st.button(T["remove_btn"], key=f"rm_{item['uid']}", use_container_width=True):
                        remove_uid = item["uid"]

        if qty_changed and remove_uid is None:
            st.rerun()

        if remove_uid is not None:
            st.session_state["kosik_fotiek"] = [
                x for x in st.session_state["kosik_fotiek"] if x["uid"] != remove_uid
            ]
            st.rerun()

        delivery_mode = st.radio(
            T["delivery_label"],
            options=["post", "packeta", "pickup"],
            format_func=lambda x: (
                T["delivery_post"]
                if x == "post"
                else (T["delivery_packeta"] if x == "packeta" else T["delivery_pickup"])
            ),
            horizontal=True,
            key="delivery_mode_radio",
        )
        is_pickup = delivery_mode == "pickup"
        is_packeta = delivery_mode == "packeta"

        if "packeta_map_center" not in st.session_state:
            st.session_state["packeta_map_center"] = (48.5600, 18.1700)
        if "packeta_map_points" not in st.session_state:
            st.session_state["packeta_map_points"] = []
        if "ulozene_packeta_bod" not in st.session_state:
            st.session_state["ulozene_packeta_bod"] = ""

        packeta_point = ""
        if is_packeta:
            st.markdown(T["packeta_header"])
            if "packeta_last_query" not in st.session_state:
                st.session_state["packeta_last_query"] = ""
            if "packeta_map_ready" not in st.session_state:
                st.session_state["packeta_map_ready"] = False

            default_city_q = (st.session_state.get("ulozene_mesto_zakaznika", "") or "").strip() or "Topoľčany"
            if not st.session_state.get("packeta_search_query_initialized"):
                st.session_state["packeta_search_query"] = default_city_q
                st.session_state["packeta_search_query_initialized"] = True

            p_scol1, p_scol2 = st.columns([3, 1])
            with p_scol1:
                pkt_query = st.text_input(
                    T["packeta_search_label"],
                    placeholder=T["packeta_search_ph"],
                    key="packeta_search_query",
                )
            with p_scol2:
                st.write("")
                st.write("")
                load_pkt_clicked = st.button(T["packeta_search_btn"], key="load_pkt_map_btn", use_container_width=True)

            clean_pkt_q = (pkt_query or "").strip()
            query_changed = bool(clean_pkt_q) and (clean_pkt_q.lower() != st.session_state.get("packeta_last_query", "").lower())

            # Pri prvom otvorení mapy zobrazíme status "Načítavam mapu..." pred prvým načítaním bodov
            if not st.session_state.get("packeta_map_ready") and not st.session_state.get("packeta_map_init_started"):
                st.session_state["packeta_map_init_started"] = True
                map_load_box = st.empty()
                map_load_box.info("⏳ Načítavam mapu...")
                geo = _geocode_location_osm(clean_pkt_q or "Topoľčany")
                if geo:
                    clat, clon, _ = geo
                    st.session_state["packeta_map_center"] = (clat, clon)
                st.session_state["packeta_map_ready"] = True
                map_load_box.empty()
                st.rerun()

            if load_pkt_clicked or query_changed or (not st.session_state["packeta_map_points"] and not st.session_state.get("packeta_empty_checked")):
                target_q = clean_pkt_q or "Topoľčany"
                loading_box = st.empty()
                loading_box.info("⏳ Načítavam odberné miesta...")
                geo = _geocode_location_osm(target_q)
                if geo:
                    clat, clon, _ = geo
                    st.session_state["packeta_map_center"] = (clat, clon)
                    pts = _fetch_packeta_points_osm(clat, clon, radius_m=12000)
                    st.session_state["packeta_map_points"] = pts
                else:
                    st.session_state["packeta_map_points"] = []
                st.session_state["packeta_last_query"] = target_q
                st.session_state["packeta_empty_checked"] = True
                loading_box.empty()

            c_lat, c_lon = st.session_state["packeta_map_center"]
            pkt_pts = st.session_state["packeta_map_points"]
            if not pkt_pts:
                st.warning("Pre zadané okolie sa zatiaľ nepodarilo načítať body zo servera. Skúste kliknúť na **Načítať body na mape** alebo zadať názov/adresu Z-BOXu priamo nižšie.")
            _render_packeta_leaflet_map(c_lat, c_lon, pkt_pts, height=330)

            if pkt_pts:
                pt_names = [""] + [p["name"] for p in pkt_pts]
                chosen_from_list = st.selectbox(
                    "Alebo vyberte Z-BOX / výdajné miesto zo zoznamu v okolí:",
                    options=pt_names,
                    key="packeta_list_select",
                )
                if chosen_from_list:
                    st.session_state["ulozene_packeta_bod"] = chosen_from_list

            packeta_point = st.text_input(
                T["packeta_selected_label"],
                placeholder=T["packeta_selected_ph"],
                key="ulozene_packeta_bod",
            )

        calc = calculate_order_total(celkom_ks)
        st.divider()
        st.markdown(T["summary_header"])
        effective_shipping_eur = 0.0 if is_pickup else calc["shipping_eur"]
        effective_total_eur = round(calc["magnets_eur"] + effective_shipping_eur, 2)

        s_col1, s_col2, s_col3 = st.columns(3)
        with s_col1:
            st.metric(
                label=T["summary_magnets"].format(pcs=celkom_ks),
                value=format_eur(calc["magnets_eur"]),
                delta=format_eur(calc["unit_eur"]) + (" / ks" if selected_lang == "sk" else " / pc"),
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
                value=format_eur(effective_total_eur),
            )

        if is_pickup:
            st.info(T["pickup_banner"])
        elif is_packeta:
            if calc["free_shipping"]:
                st.success(T["free_shipping_banner"])
            else:
                st.info(T["packeta_banner"])
        elif calc["free_shipping"]:
            st.success(T["free_shipping_banner"])

        st.divider()
        st.markdown(T["contact_header"])
        if is_pickup or is_packeta:
            c_det1, c_det2, c_det3 = st.columns(3)
            with c_det1:
                customer_name = st.text_input(
                    T["name_label"],
                    placeholder=T["name_ph"],
                    key="ulozene_meno_zakaznika",
                )
            with c_det2:
                customer_phone = st.text_input(
                    T["phone_label"],
                    placeholder=T["phone_ph"],
                    key="ulozene_telefon_zakaznika",
                )
            with c_det3:
                customer_email = st.text_input(
                    T["email_label"],
                    placeholder=T["email_ph"],
                    key="ulozene_email_zakaznika",
                )
            customer_city = ""
            customer_street = ""
            customer_house_no = ""
            customer_psc = ""
        else:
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
                now_dt = datetime.now()
                now_str = now_dt.strftime("%H:%M:%S")
                stamp_prefix = now_dt.strftime("%Y%m%d_%H%M%S")
                _vs_code = now_dt.strftime("%y%m%d%H%M")[:10]

                for i, item in enumerate(kosik, start=1):
                    order_id = f"{stamp_prefix}_{i:02d}_{uuid.uuid4().hex[:5]}"
                    order_folder = ORDERS_DIR / order_id
                    order_folder.mkdir(parents=True, exist_ok=True)

                    (order_folder / "cropped.png").write_bytes(item["png_bytes"])
                    meta_content = "\n".join([
                        f"name={clean_name}",
                        f"vs={_vs_code}",
                        f"phone={clean_phone}",
                        f"email={clean_email}",
                        f"city={clean_city}",
                        f"street={clean_street}",
                        f"house_no={clean_house_no}",
                        f"psc={clean_psc}",
                        f"address={clean_address}",
                        f"qty={int(item['qty'])}",
                        f"orient={item['orient']}",
                        f"delivery={'pickup' if is_pickup else ('packeta' if is_packeta else 'post')}",
                        f"packeta_point={packeta_point.strip() if is_packeta else ''}",
                        f"order_total_eur={format(effective_total_eur, '.2f')}",
                        f"time={now_str}",
                        "printed=false",
                    ])
                    (order_folder / "meta.txt").write_text(meta_content, encoding="utf-8")

                calc_summary = calculate_order_total(celkom_ks)
                suma_str = format_eur(effective_total_eur)
                doprava_str = "Osobný odber (0,00 €)" if is_pickup else ("Zadarmo (vianočná akcia od 5 ks)" if calc_summary["free_shipping"] else format_eur(calc_summary["shipping_eur"]))
                tg_lines = [
                    "🧲 Nová objednávka – Majami studio",
                    f"VS: {_vs_code}",
                    f"Čas: {now_str}",
                    f"Zákazník: {clean_name}",
                    f"Počet fotiek: {len(kosik)} | Spolu: {celkom_ks} ks",
                    f"Spôsob prevzatia: {'Osobný odber' if is_pickup else ('Packeta / Z-BOX' if is_packeta else 'Poštou')}",
                    f"Poštovné: {doprava_str}",
                    f"Suma: {suma_str}",
                ]
                if clean_phone:
                    tg_lines.append(f"Telefón: {clean_phone}")
                if clean_email:
                    tg_lines.append(f"E-mail: {clean_email}")
                if is_packeta and packeta_point.strip():
                    tg_lines.append(f"Packeta Z-BOX / bod: {packeta_point.strip()}")
                if clean_address:
                    tg_lines.append(f"Adresa: {clean_address}")

                tg_ok, tg_err = send_telegram_order_notification("\n".join(tg_lines))
                if not tg_ok:
                    st.session_state["tg_last_warning"] = tg_err
                st.session_state["posledna_platba"] = {
                    "amount": float(effective_total_eur),
                    "vs": _vs_code,
                    "note": clean_name,
                    "created_at": time.time(),
                }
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

    if st.session_state.get("posledna_platba"):
        _p_info = st.session_state["posledna_platba"]
        _cfg_iban, _cfg_ben, _cfg_bic = get_payment_config()
        st.divider()
        st.markdown("#### 💳 Platba cez QR kód / bankový prevod")
        _iban_to_use = _cfg_iban
        if not _iban_to_use:
            _iban_to_use = st.text_input(
                "IBAN príjemcu (pre zobrazenie QR platby)",
                value="",
                placeholder="napr. SK31 1200 0000 1987 4263 7541",
                key="runtime_payment_iban",
            ).replace(" ", "").upper()

        _amt_val = float(_p_info.get("amount", 0.0))
        _vs_val = str(_p_info.get("vs", ""))
        _note_val = str(_p_info.get("note", ""))

        if _iban_to_use and _amt_val > 0:
            _pay_str = build_pay_by_square_payload(
                iban=_iban_to_use,
                amount_eur=_amt_val,
                vs=_vs_val,
                note=_note_val,
                beneficiary=_cfg_ben,
                bic=_cfg_bic,
            )
            _pay_qr_img = make_pay_qr_bytes(_pay_str)
            _pq_c1, _pq_c2 = st.columns([1, 2])
            with _pq_c1:
                st.image(_pay_qr_img, caption="Naskenujte v bankovej aplikácii", width=210)
            with _pq_c2:
                st.markdown(f"**Príjemca:** {_cfg_ben}")
                st.markdown(f"**IBAN:** `{_iban_to_use}`")
                if _cfg_bic:
                    st.markdown(f"**BIC / SWIFT:** `{_cfg_bic}`")
                st.markdown(f"**Suma:** **{format_eur(_amt_val)}**")
                st.markdown(f"**Variabilný symbol (VS):** `{_vs_val}`")
                if _note_val:
                    st.markdown(f"**Poznámka / správa:** {_note_val}")
        else:
            st.info(
                f"Suma na úhradu: **{format_eur(_amt_val)}** | Variabilný symbol: `{_vs_val}`. "
                "Doplň IBAN (v Streamlit Secrets `PAYMENT_IBAN` alebo do poľa vyššie), aby sa vygeneroval QR kód."
            )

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

    st.markdown("### 1. Tlač A4")

    if not any(p.exists() for p in TEMPLATE_PATHS.values()):
        st.error("Chýba súbor šablóny. Vlož súbory šablón (sablona 1.pdf až sablona 5.pdf) do priečinka s aplikáciou.")

    orders = load_orders()
    unprinted = [o for o in orders if not o["printed"]]

    st.write(f"Nezotlačené položky: {len(unprinted)} | Celkom prijatých: {len(orders)}")

    grouped_orders_map: dict[str, dict] = {}
    for o in orders:
        parts = str(o["id"]).split("_")
        batch_prefix = f"{parts[0]}_{parts[1]}" if len(parts) >= 2 else str(o["id"])
        grp_key = f"{batch_prefix}__{o['name']}"
        if grp_key not in grouped_orders_map:
            grouped_orders_map[grp_key] = {
                "grp_key": grp_key,
                "name": o["name"],
                "vs": o.get("vs", ""),
                "phone": o.get("phone", ""),
                "email": o.get("email", ""),
                "address": o.get("address", ""),
                "delivery": o.get("delivery", "post"),
                "packeta_point": o.get("packeta_point", ""),
                "time": o.get("time", ""),
                "items": [],
            }
        grouped_orders_map[grp_key]["items"].append(o)
    grouped_orders = list(grouped_orders_map.values())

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
        st.markdown(
            """
            <style>
            .majami-unprinted-thumb {
                width: 100%;
                height: 150px;
                object-fit: cover;
                border-radius: 8px;
                display: block;
            }
            .majami-unprinted-cap {
                font-size: 0.82rem;
                line-height: 1.25;
                margin-top: 4px;
                margin-bottom: 10px;
                word-break: break-word;
            }
            </style>
            """,
            unsafe_allow_html=True,
        )
        n_items = len(all_for_sheet)
        if n_items > 0:
            import base64 as _b64_mod
            for row_start in range(0, n_items, 5):
                row_items = all_for_sheet[row_start : row_start + 5]
                cols = st.columns(len(row_items))
                for i, s in enumerate(row_items):
                    pos_num = row_start + i + 1
                    with cols[i]:
                        _img_b64 = _b64_mod.b64encode(Path(s["img_path"]).read_bytes()).decode("ascii")
                        _cap_txt = f"Poz. {pos_num}: {s['label']}"
                        st.markdown(
                            f'<img src="data:image/png;base64,{_img_b64}" alt="{_cap_txt}" class="majami-unprinted-thumb" />'
                            f'<div class="majami-unprinted-cap">{_cap_txt}</div>',
                            unsafe_allow_html=True,
                        )

        # Zoskupenie nezotlačených položiek podľa zákazníka pre výber pred generovaním PNG
        unprinted_by_customer: dict[str, dict] = {}
        for o in unprinted:
            cust_key = str(o["name"])
            if cust_key not in unprinted_by_customer:
                unprinted_by_customer[cust_key] = {
                    "name": cust_key,
                    "pcs": 0,
                    "items": [],
                }
            unprinted_by_customer[cust_key]["pcs"] += int(o["qty"])
            unprinted_by_customer[cust_key]["items"].append(o)

        selected_sheet_items: list[dict] = []
        if unprinted_by_customer:
            st.markdown("**Vyber zákazníkov na vygenerovanie tlačového PNG:**")
            for cust_idx, (cust_key, c_info) in enumerate(unprinted_by_customer.items()):
                chk_key = f"gen_png_cust_{cust_idx}_{cust_key}"
                if chk_key not in st.session_state:
                    st.session_state[chk_key] = True
                is_cust_selected = st.checkbox(
                    f"{c_info['name']} — {c_info['pcs']} ks",
                    key=chk_key,
                )
                if is_cust_selected:
                    total_for_name = c_info["pcs"]
                    seen_idx = 0
                    for o in c_info["items"]:
                        for _ in range(int(o["qty"])):
                            seen_idx += 1
                            label = (
                                f"{o['name']}"
                                if total_for_name == 1
                                else f"{o['name']} ({seen_idx}/{total_for_name})"
                            )
                            selected_sheet_items.append({
                                "order_id": o["id"],
                                "label": label,
                                "img_path": o["img_path"],
                                "orient": o["orient"],
                            })

        if selected_sheet_items and any(p.exists() for p in TEMPLATE_PATHS.values()):
            if st.button("🖨️ Vygenerovať tlačové PNG (A4 - 300 DPI)", type="primary"):
                png_data, file_name, mime_type = render_multi_page_a4_png(selected_sheet_items)
                st.session_state["last_png_data"] = png_data
                st.session_state["last_png_name"] = file_name
                st.session_state["last_png_mime"] = mime_type
                st.session_state["last_png_slots"] = selected_sheet_items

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
    st.markdown("### 2. Zoznam objednávok a čistenie")

    if not orders:
        st.info("Zatiaľ tu nie sú žiadne prijaté fotky.")
    else:
        selected_printed_item_ids: set[str] = set()
        selected_printed_orders_count = 0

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
                vs_tag = f" | VS: {grp['vs']}" if grp.get("vs") else ""
                expander_label = f"{status_icon} {grp['name']}{vs_tag} ({len(grp_items)} fotiek, {total_grp_pcs} ks)"
                with st.expander(expander_label, expanded=False):
                    details = []
                    if grp.get("vs"):
                        details.append(f"🔢 VS: {grp['vs']}")
                    if grp.get("phone"):
                        details.append(f"📞 {grp['phone']}")
                    if grp.get("email"):
                        details.append(f"✉️ {grp['email']}")
                    if grp.get("packeta_point"):
                        details.append(f"📦 Packeta: {grp['packeta_point']}")
                    elif grp.get("delivery") == "pickup":
                        details.append("📦 Osobný odber")
                    if grp.get("address"):
                        details.append(f"🏠 {grp['address']}")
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

        printed_orders = [o for o in orders if o.get("printed")]

        def _run_delete_selected_printed():
            removed_cnt = delete_printed_orders(printed_orders, allowed_ids=selected_printed_item_ids)
            st.session_state["deleted_printed_count"] = removed_cnt
            for grp in grouped_orders[:30]:
                k = f"sel_ord_{grp['grp_key']}"
                if k in st.session_state:
                    st.session_state[k] = False

        if st.session_state.get("deleted_printed_count"):
            st.success(f"Vymazaných {st.session_state.pop('deleted_printed_count')} vytlačených položiek.")

        st.button(
            f"🗑️ Vymazať zaškrtnuté vytlačené objednávky ({selected_printed_orders_count})",
            disabled=not selected_printed_item_ids,
            on_click=_run_delete_selected_printed,
        )

    st.divider()
    st.markdown("### 3. Záloha a QR kód")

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
