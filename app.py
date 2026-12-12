import streamlit as st
import pandas as pd
import io
import json
import zipfile
from PIL import Image
from google import genai
from google.genai import types
from supabase import create_client, Client

# --- SAYFA AYARLARI (MOBİL UYUMLU) ---
st.set_page_config(page_title="Gezegen Mezat Katalog", page_icon="📚", layout="centered")

# --- SUPABASE BAĞLANTISI ---
SUPABASE_URL = st.secrets["SUPABASE_URL"]
SUPABASE_KEY = st.secrets["SUPABASE_KEY"]
supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

# --- GEZEGEN MEZAT KATALOG KURALLARI (PROMPT) ---
KATALOG_PROMPT = """
Sen deneyimli bir sahaf ve müzayede katalog uzmanısın. Sana verilen kitap/efemera fotoğraflarını incele ve aşağıdaki kurallara kesinlikle uyarak JSON formatında çıktı ver:

1. ÜRÜN ADI (Başlık):
   - Kısa ve öz olmalı, gereksiz detaylar açıklamaya bırakılmalı.
   - Eser imzalı veya ithaflı ise başlık kesinlikle şu formatta başlamalı: "Yazar Adı İTHAFLI VE İMZALI: Kitap Adı"
   - Kabin fotoğrafları için "kabine" yerine "Kabin Foto" terimini kullan.
   - Yabancı dildeki eserlerde başlığın Türkçe çevirisini veya alt başlığını parantez içinde belirt.

2. ÜRÜN AÇIKLAMASI:
   - Tek paragraf halinde düzenli künye ve özet sun: Yazar, Çevirmen/Editör, Yayınevi, Basım Yeri, Basım Yılı, Sayfa Sayısı, Ebat, Cilt/Dil bilgisi ve kısa içerik özeti.
   - Sayfa sayılarında ek/roma rakamlı kısımları köşeli parantez içinde yaz (Örn: [31 + 1] sayfa veya 219 + [1] sayfa).
   - "Yüksek", "anıtsal", "zirvesi", "imkansız" gibi iddialı veya abartılı sıfatlar kullanma; sade ve gerçekçi bir dil kullan.
   - Fiziksel kusur veya kondisyon yorumu ("yıpranma", "aşınma", "bükülme", "iyi durumda" vb.) KESİNLİKLE YAZMA; kondisyon bilgisini kullanıcı kendi ekleyecek.

Sadece şu JSON yapısını döndür:
{
  "urun_adi": "...",
  "urun_aciklamasi": "..."
}
"""

# --- OTURUM VE HAFIZA YÖNETİMİ ---
if "user" not in st.session_state:
    st.session_state.user = None
if "aktif_fotolar" not in st.session_state:
    st.session_state.aktif_fotolar = []
if "arsiv_zip_dosyalari" not in st.session_state:
    st.session_state.arsiv_zip_dosyalari = {}  # {"1-1.jpg": bytes, "1-2.jpg": bytes, ...}
if "cam_sayac" not in st.session_state:
    st.session_state.cam_sayac = 0

def gorsel_optimize_et(img: Image.Image) -> bytes:
    if img.mode in ("RGBA", "P"):
        img = img.convert("RGB")
    max_boyut = 1600
    if max(img.size) > max_boyut:
        img.thumbnail((max_boyut, max_boyut), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88)
    return buf.getvalue()

def giris_ekrani():
    st.title("📚 Mezat Katalog Asistanı")
    st.caption("Kişiye Özel ve Ekip Uyumlu Akıllı Katalog Sistemi")
    
    tab1, tab2 = st.tabs(["Giriş Yap", "Kayıt Ol"])
    
    with tab1:
        email = st.text_input("E-posta", key="login_email")
        password = st.text_input("Şifre", type="password", key="login_pass")
        if st.button("Giriş Yap", use_container_width=True):
            try:
                res = supabase.auth.sign_in_with_password({"email": email, "password": password})
                st.session_state.user = res.user
                st.rerun()
            except Exception as e:
                st.error(f"Giriş başarısız: {e}")

    with tab2:
        new_email = st.text_input("E-posta", key="reg_email")
        new_password = st.text_input("Şifre (En az 6 karakter)", type="password", key="reg_pass")
        satici = st.text_input("Mağaza / Satıcı Adınız (Örn: gezegen)", key="reg_satici")
        ekip_kodu = st.text_input("Ortak Ekip Kodu (İsteğe bağlı)", key="reg_ekip")
        if st.button("Hesap Oluştur", use_container_width=True):
            try:
                res = supabase.auth.sign_up({"email": new_email, "password": new_password})
                if res.user:
                    supabase.table("user_settings").insert({
                        "user_id": res.user.id,
                        "satici_adi": satici if satici else "gezegen",
                        "ekip_kodu": ekip_kodu if ekip_kodu else str(res.user.id)
                    }).execute()
                    st.success("Hesabınız oluşturuldu! Giriş Yap sekmesinden giriş yapabilirsiniz.")
            except Exception as e:
                st.error(f"Kayıt hatası: {e}")

if not st.session_state.user:
    giris_ekrani()
    st.stop()

# --- KULLANICI AYARLARINI ÇEK ---
user_id = st.session_state.user.id
ayar_res = supabase.table("user_settings").select("*").eq("user_id", user_id).execute()
if not ayar_res.data:
    supabase.table("user_settings").insert({"user_id": user_id, "ekip_kodu": str(user_id)}).execute()
    ayar_res = supabase.table("user_settings").select("*").eq("user_id", user_id).execute()
ayarlar = ayar_res.data[0]
aktif_ekip_kodu = ayarlar.get("ekip_kodu") or str(user_id)

# --- ANA UYGULAMA EKRANI ---
col_baslik, col_cikis = st.columns([4, 1])
with col_baslik:
    st.subheader(f"📚 {ayarlar['satici_adi'].upper()} Katalog")
with col_cikis:
    if st.button("Çıkış"):
        supabase.auth.sign_out()
        st.session_state.user = None
        st.rerun()

tab_ekle, tab_liste, tab_ayar = st.tabs(["➕ Yeni Lot Ekle", "📋 Katalog Listem", "⚙️ Ayarlar"])

# --- 1. SEKME: YENİ LOT EKLE ---
with tab_ekle:
    if not ayarlar.get("gemini_api_key"):
        st.warning("⚠️ Başlamadan önce 'Ayarlar' sekmesinden kendi Gemini API anahtarınızı kaydedin.")
    else:
        mevcut_lotlar = supabase.table("katalog_lotlari").select("order_no").eq("ekip_kodu", aktif_ekip_kodu).execute().data
        siradaki_order = len(mevcut_lotlar)
        siradaki_sira_no = siradaki_order + 1
        siradaki_lot_no = f"Lot {siradaki_sira_no}"

        st.info(f"Sıradaki Kayıt: **{siradaki_lot_no}** (OrderNo: {siradaki_order})")
        
        kaynak = st.radio("Görsel Kaynağı", ["📸 Kamerayla Çek (Arka Arkaya)", "🖼️ Galeriden Çoklu Seç"], horizontal=True)
        
        if kaynak == "📸 Kamerayla Çek (Arka Arkaya)":
            st.caption("Sırayla: **1. Ön Kapak**, **2. Arka Kapak**, **3. Künye**, **4. İç Sayfa/İmza** çekip havuza ekleyin.")
            foto = st.camera_input(f"Fotoğraf Çek ({len(st.session_state.aktif_fotolar)} / 4 eklendi)", key=f"cam_{st.session_state.cam_sayac}")
            if foto:
                if st.button("➕ Bu Fotoğrafı Lota Ekle", use_container_width=True):
                    st.session_state.aktif_fotolar.append(Image.open(foto))
                    st.session_state.cam_sayac += 1
                    st.rerun()
        else:
            dosyalar = st.file_uploader(
                "Fotoğrafları sırayla seçin (1. Ön Kapak, 2. Arka Kapak, 3. Künye, 4. İç Sayfa)", 
                type=["jpg", "jpeg", "png", "webp"], 
                accept_multiple_files=True,
                key=f"galeri_{st.session_state.cam_sayac}"
            )
            if dosyalar:
                if st.button(f"➕ Seçilen {len(dosyalar)} Fotoğrafı Lota Ekle", use_container_width=True):
                    for d in dosyalar:
                        st.session_state.aktif_fotolar.append(Image.open(d))
                    st.session_state.cam_sayac += 1
                    st.rerun()

        # Havuzda Biriken Fotoğrafları Göster
        if st.session_state.aktif_fotolar:
            st.markdown(f"**Bu Lot İçin Eklenen Fotoğraflar ({len(st.session_state.aktif_fotolar)} Adet):**")
            etiketler = ["1-1 (Ön Kapak)", "1-2 (Arka Kapak)", "3. Künye", "4. İç/İmza"]
            cols = st.columns(min(len(st.session_state.aktif_fotolar), 4))
            for idx, img in enumerate(st.session_state.aktif_fotolar):
                with cols[idx % 4]:
                    etiket = etiketler[idx] if idx < len(etiketler) else f"{idx+1}. Foto"
                    st.image(img, caption=etiket, use_container_width=True)
            
            c_sil, c_ai = st.columns([1, 2])
            with c_sil:
                if st.button("🗑️ Fotoğrafları Temizle", use_container_width=True):
                    st.session_state.aktif_fotolar = []
                    st.session_state.cam_sayac += 1
                    st.rerun()
            with c_ai:
                if st.button("✨ Yapay Zeka ile Künye Üret", type="primary", use_container_width=True):
                    with st.spinner("Tüm fotoğraflar inceleniyor ve katalog kurallarına göre yazılıyor..."):
                        try:
                            client = genai.Client(api_key=ayarlar["gemini_api_key"])
                            icerik = st.session_state.aktif_fotolar + [KATALOG_PROMPT]
                            response = client.models.generate_content(
                                model="gemini-2.5-flash",
                                contents=icerik,
                                config=types.GenerateContentConfig(response_mime_type="application/json")
                            )
                            sonuc = json.loads(response.text)
                            st.session_state["taslak_ad"] = sonuc.get("urun_adi", "")
                            st.session_state["taslak_aciklama"] = sonuc.get("urun_aciklamasi", "")
                        except Exception as e:
                            st.error(f"AI Hatası: {e}")

        # Form Alanları (AI sonrası düzenlenebilir)
        with st.form("lot_kayit_formu"):
            satici_adi = st.text_input("Satıcı Adı", value=ayarlar.get("satici_adi", "gezegen"))
            lot_no = st.text_input("Lot No", value=siradaki_lot_no)
            urun_adi = st.text_input("Ürün Adı", value=st.session_state.get("taslak_ad", ""))
            urun_aciklamasi = st.text_area("Ürün Açıklaması (Kondisyonu ekleyebilirsiniz)", value=st.session_state.get("taslak_aciklama", ""), height=130)
            
            c1, c2 = st.columns(2)
            with c1:
                acilis_fiyati = st.number_input("Açılış Fiyatı (TL)", min_value=0, value=5, step=5)
            with c2:
                kondisyon = st.selectbox("Kondisyon", ["A", "B", "C", "D"], index=0)

            kaydet = st.form_submit_button("✅ Kataloğa Kaydet ve Kapakları Arşivle", use_container_width=True)
            if kaydet:
                if not urun_adi:
                    st.error("Lütfen Ürün Adı alanını doldurun.")
                else:
                    supabase.table("katalog_lotlari").insert({
                        "user_id": user_id,
                        "ekip_kodu": aktif_ekip_kodu,
                        "satici_adi": satici_adi,
                        "urun_adi": urun_adi,
                        "lot_no": lot_no,
                        "urun_aciklamasi": urun_aciklamasi,
                        "acilis_fiyati": acilis_fiyati,
                        "komisyon_orani": ayarlar.get("varsayilan_komisyon", 0),
                        "komisyon_kdv_orani": ayarlar.get("varsayilan_komisyon_kdv", 0),
                        "kdv_orani": ayarlar.get("varsayilan_kdv", 0),
                        "order_no": siradaki_order,
                        "kondisyon": kondisyon
                    }).execute()

                    # Lot numarasındaki rakamı al (Örn: "Lot 1" -> "1")
                    lot_rakam = "".join(filter(str.isdigit, lot_no)) or str(siradaki_sira_no)
                    
                    # İlk 2 fotoğrafı (Ön Kapak: X-1.jpg, Arka Kapak: X-2.jpg) ZIP arşivine ekle
                    if len(st.session_state.aktif_fotolar) >= 1:
                        st.session_state.arsiv_zip_dosyalari[f"{lot_rakam}-1.jpg"] = gorsel_optimize_et(st.session_state.aktif_fotolar[0])
                    if len(st.session_state.aktif_fotolar) >= 2:
                        st.session_state.arsiv_zip_dosyalari[f"{lot_rakam}-2.jpg"] = gorsel_optimize_et(st.session_state.aktif_fotolar[1])

                    st.session_state["taslak_ad"] = ""
                    st.session_state["taslak_aciklama"] = ""
                    st.session_state.aktif_fotolar = []
                    st.session_state.cam_sayac += 1
                    st.success(f"{lot_no} kaydedildi ve ön/arka kapak fotoğrafları ({lot_rakam}-1.jpg, {lot_rakam}-2.jpg) indirme klasörüne eklendi!")
                    st.rerun()

# --- 2. SEKME: KATALOG LİSTEM, EXCEL VE KAPAK FOTOĞRAFLARI ZIP İNDİRME ---
with tab_liste:
    lotlar_res = supabase.table("katalog_lotlari").select("*").eq("ekip_kodu", aktif_ekip_kodu).order("order_no").execute()
    lotlar = lotlar_res.data

    if not lotlar:
        st.info("Henüz kaydedilmiş lot bulunmuyor.")
    else:
        df = pd.DataFrame(lotlar)
        sutun_haritasi = {
            "satici_adi": "Satıcı Adı",
            "urun_adi": "Ürün Adı",
            "lot_no": "Lot No",
            "urun_aciklamasi": "Ürün Açıklaması",
            "acilis_fiyati": "Açılış Fiyatı",
            "komisyon_orani": "Komisyon Oranı",
            "komisyon_kdv_orani": "Komisyonun KDV Oranı",
            "kdv_orani": "KDV Oranı",
            "order_no": "OrderNo",
            "kondisyon": "Kondisyon"
        }
        export_df = df[list(sutun_haritasi.keys())].rename(columns=sutun_haritasi)
        
        st.dataframe(export_df, use_container_width=True)

        # 1. Excel İndirme Butonu
        excel_buffer = io.BytesIO()
        with pd.ExcelWriter(excel_buffer, engine="openpyxl") as writer:
            export_df.to_excel(writer, index=False, sheet_name="Katalog")
        
        st.download_button(
            label="📥 Müzayede APP Uyumlu Excel (.xlsx) İndir",
            data=excel_buffer.getvalue(),
            file_name=f"{ayarlar['satici_adi']}_muzayede_katalog.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True
        )

        # 2. Ön ve Arka Kapak Fotoğraflarını ZIP Klasörü Olarak İndirme
        if st.session_state.arsiv_zip_dosyalari:
            zip_buffer = io.BytesIO()
            with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
                for dosya_adi, dosya_byte in st.session_state.arsiv_zip_dosyalari.items():
                    zf.writestr(f"Kapak_Fotograflari/{dosya_adi}", dosya_byte)
            
            st.download_button(
                label=f"🗂️ Ön ve Arka Kapak Fotoğraflarını İndir ({len(st.session_state.arsiv_zip_dosyalari)} Adet .ZIP)",
                data=zip_buffer.getvalue(),
                file_name=f"{ayarlar['satici_adi']}_kapak_fotograflari.zip",
                mime="application/zip",
                use_container_width=True
            )
            st.caption("İndirilen ZIP dosyasının içindeki 'Kapak_Fotograflari' klasöründe tüm görseller 1-1.jpg, 1-2.jpg, 2-1.jpg, 2-2.jpg şeklinde hazır bulunur.")

        # 3. CSV İndirme Butonu
        csv_data = export_df.to_csv(index=False).encode("utf-8-sig")
        st.download_button(
            label="📄 CSV Olarak İndir",
            data=csv_data,
            file_name=f"{ayarlar['satici_adi']}_muzayede_katalog.csv",
            mime="text/csv",
            use_container_width=True
        )

# --- 3. SEKME: KİŞİYE ÖZEL AYARLAR ---
with tab_ayar:
    st.subheader("Mağaza, Ekip ve API Ayarları")
    with st.form("ayar_formu"):
        yeni_satici = st.text_input("Varsayılan Satıcı Adı", value=ayarlar.get("satici_adi", "gezegen"))
        yeni_ekip = st.text_input("Ortak Ekip Kodu", value=aktif_ekip_kodu)
        yeni_api = st.text_input("Kişisel Gemini API Anahtarınız", value=ayarlar.get("gemini_api_key") or "", type="password")
        
        c1, c2, c3 = st.columns(3)
        with c1:
            komisyon = st.number_input("Komisyon Oranı", value=float(ayarlar.get("varsayilan_komisyon", 0)))
        with c2:
            kom_kdv = st.number_input("Komisyon KDV", value=float(ayarlar.get("varsayilan_komisyon_kdv", 0)))
        with c3:
            kdv = st.number_input("KDV Oranı", value=float(ayarlar.get("varsayilan_kdv", 0)))

        if st.form_submit_button("Ayarları Kaydet", use_container_width=True):
            supabase.table("user_settings").update({
                "satici_adi": yeni_satici,
                "ekip_kodu": yeni_ekip,
                "gemini_api_key": yeni_api,
                "varsayilan_komisyon": komisyon,
                "varsayilan_komisyon_kdv": kom_kdv,
                "varsayilan_kdv": kdv
            }).eq("user_id", user_id).execute()
            st.success("Ayarlarınız güncellendi!")
            st.rerun()