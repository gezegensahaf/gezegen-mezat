import streamlit as st
import pandas as pd
import io
import json
import zipfile
from datetime import datetime
from PIL import Image, ImageOps
from google import genai
from google.genai import types
from supabase import create_client, Client

st.set_page_config(page_title="Gezegen Mezat Katalog", page_icon="📚", layout="centered")

SUPABASE_URL = st.secrets["SUPABASE_URL"]
SUPABASE_KEY = st.secrets["SUPABASE_KEY"]

@st.cache_resource
def get_supabase() -> Client:
    return create_client(SUPABASE_URL, SUPABASE_KEY)

supabase = get_supabase()

KATALOG_PROMPT = """
Sen deneyimli bir sahaf ve müzayede katalog uzmanısın. Sana verilen kitap/efemera fotoğraflarını incele ve aşağıdaki kurallara KESİNLİKLE uyarak JSON formatında çıktı ver:

1. ÜRÜN ADI (Başlık):
   - Kısa ve öz olmalı, gereksiz detaylar açıklamaya bırakılmalı.
   - Eser imzalı veya ithaflı ise başlık kesinlikle şu formatta başlamalı: "Yazar Adı İTHAFLI VE İMZALI: Kitap Adı"
   - Kabin fotoğrafları için "kabine" yerine "Kabin Foto" terimini kullan.
   - Yabancı dildeki eserlerde başlığın Türkçe çevirisini veya alt başlığını parantez içinde belirt.

2. ÜRÜN AÇIKLAMASI (Künye ve Özet Formatı):
   - Açıklama KESİNLİKLE şu birebir kalıba ve sıraya uygun tek paragraf olmalıdır:
     "Yazar Adı, Çevirmen/Hazırlayan (varsa), Yayınevi, Basım Yeri, Basım Yılı, Baskı Bilgisi (varsa, örn: Birinci Basım), Sayfa Sayısı, Ebat (cm), Cilt Tipi, Dil. Kısa ve sade içerik özeti."
   - ÖRNEK ÇIKTI FORMATI:
     "Erendiz Özbayoğlu, M. Kabalcı Yayınevi, İstanbul, 2024, Birinci Basım, 328 + [8] sayfa, 13.5 x 19.5 cm, karton kapaklı, Türkçe. Bu eser, Latin yazarlarının eserleri yanında diğer ulus yazarlarının Latin dilinde yazılmış eserlerinden derlenen deyim, atasözü ve özdeyişleri içermektedir."
   - Sayfa sayılarında numarasız ek/roma rakamlı sayfaları mutlaka köşeli parantez içinde yaz (Örn: 328 + [8] sayfa veya [31 + 1] sayfa).
   - "Yüksek", "anıtsal", "zirvesi", "imkansız" gibi iddialı veya abartılı sıfatlar kullanma; sade ve gerçekçi bir dil kullan.
   - Fiziksel kusur veya kondisyon yorumu ("yıpranma", "aşınma", "bükülme", "iyi durumda" vb.) KESİNLİKLE YAZMA; kondisyon bilgisini kullanıcı kendi ekleyecek.

Sadece şu JSON yapısını döndür:
{
  "urun_adi": "...",
  "urun_aciklamasi": "..."
}
"""

if "user" not in st.session_state:
    st.session_state.user = None
if "aktif_fotolar" not in st.session_state:
    st.session_state.aktif_fotolar = []
if "cam_sayac" not in st.session_state:
    st.session_state.cam_sayac = 0

def gorsel_hizli_yuksek_kalite(img: Image.Image) -> bytes:
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "P"):
        img = img.convert("RGB")
    if max(img.size) > 2200:
        img.thumbnail((2200, 2200), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92, optimize=True)
    return buf.getvalue()

def ai_icin_kucult(img: Image.Image) -> Image.Image:
    kopya = ImageOps.exif_transpose(img).copy()
    if kopya.mode in ("RGBA", "P"):
        kopya = kopya.convert("RGB")
    if max(kopya.size) > 1200:
        kopya.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
    return kopya

# --- KALICI OTURUM (BENİ HATIRLA) ---
if not st.session_state.user:
    url_refresh = st.query_params.get("rt")
    if url_refresh:
        try:
            res = supabase.auth.refresh_session(url_refresh)
            if res and res.user and res.session:
                st.session_state.user = res.user
                st.query_params["rt"] = res.session.refresh_token
        except Exception:
            st.query_params.clear()

def giris_ekrani():
    st.title("📚 Mezat Katalog Asistanı")
    st.caption("Kişiye Özel ve Ekip Uyumlu Akıllı Katalog Sistemi")
    tab1, tab2 = st.tabs(["Giriş Yap", "Kayıt Ol"])
    
    with tab1:
        email = st.text_input("E-posta", key="login_email")
        password = st.text_input("Şifre", type="password", key="login_pass")
        beni_hatirla = st.checkbox("Beni Hatırla (Oturumu açık tut)", value=True)
        if st.button("Giriş Yap", use_container_width=True):
            try:
                res = supabase.auth.sign_in_with_password({"email": email, "password": password})
                st.session_state.user = res.user
                if beni_hatirla and res.session:
                    st.query_params["rt"] = res.session.refresh_token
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
                        "ekip_kodu": ekip_kodu if ekip_kodu else str(res.user.id),
                        "aktif_muzayede": "Mezat-1"
                    }).execute()
                    st.success("Hesabınız oluşturuldu! Giriş Yap sekmesinden giriş yapabilirsiniz.")
            except Exception as e:
                st.error(f"Kayıt hatası: {e}")

if not st.session_state.user:
    giris_ekrani()
    st.stop()

user_id = st.session_state.user.id

if "ayarlar_cache" not in st.session_state:
    ayar_res = supabase.table("user_settings").select("*").eq("user_id", user_id).execute()
    if not ayar_res.data:
        supabase.table("user_settings").insert({"user_id": user_id, "ekip_kodu": str(user_id), "aktif_muzayede": "Mezat-1"}).execute()
        ayar_res = supabase.table("user_settings").select("*").eq("user_id", user_id).execute()
    st.session_state.ayarlar_cache = ayar_res.data[0]

ayarlar = st.session_state.ayarlar_cache
aktif_ekip_kodu = ayarlar.get("ekip_kodu") or str(user_id)
aktif_muzayede = ayarlar.get("aktif_muzayede") or "Mezat-1"

col_baslik, col_cikis = st.columns([4, 1])
with col_baslik:
    st.subheader(f"📚 {ayarlar['satici_adi'].upper()} ({aktif_muzayede})")
with col_cikis:
    if st.button("Çıkış"):
        supabase.auth.sign_out()
        st.session_state.clear()
        st.query_params.clear()
        st.rerun()

tab_ekle, tab_liste, tab_ayar = st.tabs(["➕ Yeni Lot Ekle", "📋 Katalog Listem", "⚙️ Ayarlar & Yeni Mezat"])

def get_aktif_lotlar():
    try:
        res = supabase.table("katalog_lotlari").select("*").eq("ekip_kodu", aktif_ekip_kodu).eq("muzayede_adi", aktif_muzayede).order("order_no").execute()
        return res.data
    except Exception:
        try:
            res = supabase.table("katalog_lotlari").select("*").eq("ekip_kodu", aktif_ekip_kodu).order("order_no").execute()
            return res.data
        except Exception:
            res = supabase.table("katalog_lotlari").select("*").eq("user_id", user_id).order("order_no").execute()
            return res.data

with tab_ekle:
    if not ayarlar.get("gemini_api_key"):
        st.warning("⚠️ Başlamadan önce 'Ayarlar & Yeni Mezat' sekmesinden kendi Gemini API anahtarınızı kaydedin.")
    else:
        mevcut_lotlar = get_aktif_lotlar()
        
        en_son_lot_numarasi = 0
        en_son_order_no = -1
        for l in mevcut_lotlar:
            rakamlar = "".join(filter(str.isdigit, str(l.get("lot_no", ""))))
            if rakamlar:
                en_son_lot_numarasi = max(en_son_lot_numarasi, int(rakamlar))
            if l.get("order_no") is not None:
                en_son_order_no = max(en_son_order_no, int(l.get("order_no")))

        varsayilan_sira_no = en_son_lot_numarasi + 1
        varsayilan_order = en_son_order_no + 1

        st.info(f"Aktif Katalog: **{aktif_muzayede}** | Önerilen Sıradaki Kayıt: **Lot {varsayilan_sira_no}**")
        
        kaynak = st.radio(
            "Çekim Modu", 
            ["📷 Arka Kamera (Tek Dokunuş - Yüksek Çözünürlük)", "🖥️ Tarayıcı Kamerası"], 
            horizontal=True
        )
        
        if kaynak == "📷 Arka Kamera (Tek Dokunuş - Yüksek Çözünürlük)":
            adim_etiketleri = [
                "1. Fotoğraf: ÖN KAPAK Çek (x-1.jpg olacak)", 
                "2. Fotoğraf: ARKA KAPAK Çek (x-2.jpg olacak)", 
                "3. Fotoğraf: KÜNYE Sayfası Çek (Sadece AI okuyacak)", 
                "4. Fotoğraf: İÇ SAYFA / İMZA Çek (Sadece AI okuyacak)"
            ]
            aktif_adim = adim_etiketleri[len(st.session_state.aktif_fotolar)] if len(st.session_state.aktif_fotolar) < 4 else "Ek Fotoğraf Çek (Sadece AI okuyacak)"
            
            st.markdown(f"**Şu Anki Adım:** `{aktif_adim}`")
            dosya = st.file_uploader(
                "📸 Kamerayı Aç ve Fotoğraf Çek", 
                type=["jpg", "jpeg", "png", "webp", "heic"], 
                accept_multiple_files=False,
                key=f"hd_cam_{st.session_state.cam_sayac}"
            )
            if dosya:
                img_acilan = Image.open(dosya)
                img_acilan.load()
                st.session_state.aktif_fotolar.append(img_acilan)
                st.session_state.cam_sayac += 1
                st.rerun()
        else:
            foto = st.camera_input(f"Fotoğraf Çek ({len(st.session_state.aktif_fotolar)} / 4 eklendi)", key=f"web_cam_{st.session_state.cam_sayac}")
            if foto:
                if st.button("➕ Bu Fotoğrafı Lota Ekle", use_container_width=True):
                    img_acilan = Image.open(foto)
                    img_acilan.load()
                    st.session_state.aktif_fotolar.append(img_acilan)
                    st.session_state.cam_sayac += 1
                    st.rerun()

        if st.session_state.aktif_fotolar:
            st.markdown(f"**Bu Lot İçin Çekilen Fotoğraflar ({len(st.session_state.aktif_fotolar)} Adet):**")
            etiketler = [
                "1. Ön Kapak (x-1)", 
                "2. Arka Kapak (x-2)", 
                "3. Künye (AI)", 
                "4. İç/İmza (AI)"
            ]
            cols = st.columns(min(len(st.session_state.aktif_fotolar), 4))
            for idx, img in enumerate(st.session_state.aktif_fotolar):
                with cols[idx % 4]:
                    etiket = etiketler[idx] if idx < len(etiketler) else f"{idx+1}. Foto (AI)"
                    st.image(img, caption=etiket, use_container_width=True)
            
            foto_secenekleri = [f"{i+1}. Fotoğraf ({etiketler[i] if i < len(etiketler) else 'Ek'})" for i in range(len(st.session_state.aktif_fotolar))]
            c_kapak1, c_kapak2 = st.columns(2)
            with c_kapak1:
                on_kapak_idx = st.selectbox("Ön Kapak (x-1.jpg) Hangisi?", range(len(foto_secenekleri)), format_func=lambda x: foto_secenekleri[x], index=0)
            with c_kapak2:
                varsayilan_arka = 1 if len(foto_secenekleri) > 1 else 0
                arka_kapak_idx = st.selectbox("Arka Kapak (x-2.jpg) Hangisi?", range(len(foto_secenekleri)), format_func=lambda x: foto_secenekleri[x], index=varsayilan_arka)

            c_sil, c_ai = st.columns([1, 2])
            with c_sil:
                if st.button("🗑️ Fotoğrafları Temizle", use_container_width=True):
                    st.session_state.aktif_fotolar = []
                    st.session_state.cam_sayac += 1
                    st.rerun()
            with c_ai:
                if st.button("✨ Yapay Zeka ile Künye Üret", type="primary", use_container_width=True):
                    with st.spinner("Fotoğraflar inceleniyor ve Gezegen Mezat kalıbına göre yazılıyor..."):
                        try:
                            client = genai.Client(api_key=ayarlar["gemini_api_key"])
                            ai_fotolar = [ai_icin_kucult(img) for img in st.session_state.aktif_fotolar]
                            icerik = ai_fotolar + [KATALOG_PROMPT]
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

        with st.form("lot_kayit_formu"):
            c_ust1, c_ust2 = st.columns([2, 1])
            with c_ust1:
                satici_adi = st.text_input("Satıcı Adı", value=ayarlar.get("satici_adi", "gezegen"))
            with c_ust2:
                lot_sayisi_input = st.number_input("Lot Numarası", min_value=1, value=varsayilan_sira_no, step=1)
                
            urun_adi = st.text_input("Ürün Adı", value=st.session_state.get("taslak_ad", ""))
            urun_aciklamasi = st.text_area("Ürün Açıklaması (Kondisyonu ekleyebilirsiniz)", value=st.session_state.get("taslak_aciklama", ""), height=130)
            
            c1, c2 = st.columns(2)
            with c1:
                acilis_fiyati = st.number_input("Açılış Fiyatı (TL)", min_value=0, value=5, step=5)
            with c2:
                kondisyon = st.selectbox("Kondisyon", ["A", "B", "C", "D"], index=0)

            kaydet = st.form_submit_button("✅ Kataloğa Kaydet ve Kapakları Buluta Yükle", use_container_width=True)
            if kaydet:
                if not urun_adi:
                    st.error("Lütfen Ürün Adı alanını doldurun.")
                else:
                    with st.spinner("Kaydediliyor ve kapaklar buluta yükleniyor..."):
                        try:
                            secilen_lot_no = f"Lot {int(lot_sayisi_input)}"
                            hesaplanan_order = max(varsayilan_order, int(lot_sayisi_input) - 1)
                            
                            veri = {
                                "user_id": user_id,
                                "ekip_kodu": aktif_ekip_kodu,
                                "muzayede_adi": aktif_muzayede,
                                "satici_adi": satici_adi,
                                "urun_adi": urun_adi,
                                "lot_no": secilen_lot_no,
                                "urun_aciklamasi": urun_aciklamasi,
                                "acilis_fiyati": acilis_fiyati,
                                "komisyon_orani": ayarlar.get("varsayilan_komisyon", 0),
                                "komisyon_kdv_orani": ayarlar.get("varsayilan_komisyon_kdv", 0),
                                "kdv_orani": ayarlar.get("varsayilan_kdv", 0),
                                "order_no": hesaplanan_order,
                                "kondisyon": kondisyon
                            }
                            try:
                                supabase.table("katalog_lotlari").insert(veri).execute()
                            except Exception:
                                veri.pop("muzayede_adi", None)
                                supabase.table("katalog_lotlari").insert(veri).execute()

                            lot_rakam = str(int(lot_sayisi_input))
                            temiz_ekip = "".join(c for c in aktif_ekip_kodu if c.isalnum()) or str(user_id)
                            temiz_mezat = "".join(c for c in aktif_muzayede if c.isalnum()) or "Mezat1"
                            klasor_yolu = f"{temiz_ekip}/{temiz_mezat}"
                            
                            yuklenenler = []
                            if len(st.session_state.aktif_fotolar) >= 1:
                                f1_bytes = gorsel_hizli_yuksek_kalite(st.session_state.aktif_fotolar[on_kapak_idx])
                                supabase.storage.from_("kapak_fotograflari").upload(
                                    path=f"{klasor_yolu}/{lot_rakam}-1.jpg",
                                    file=f1_bytes,
                                    file_options={"content-type": "image/jpeg", "upsert": "true"}
                                )
                                yuklenenler.append(f"{lot_rakam}-1.jpg")
                            if len(st.session_state.aktif_fotolar) >= 2:
                                f2_bytes = gorsel_hizli_yuksek_kalite(st.session_state.aktif_fotolar[arka_kapak_idx])
                                supabase.storage.from_("kapak_fotograflari").upload(
                                    path=f"{klasor_yolu}/{lot_rakam}-2.jpg",
                                    file=f2_bytes,
                                    file_options={"content-type": "image/jpeg", "upsert": "true"}
                                )
                                yuklenenler.append(f"{lot_rakam}-2.jpg")

                            st.session_state["taslak_ad"] = ""
                            st.session_state["taslak_aciklama"] = ""
                            st.session_state.aktif_fotolar = []
                            st.session_state.cam_sayac += 1
                            st.success(f"{secilen_lot_no} ve kapakları ({', '.join(yuklenenler)}) buluta kaydedildi!")
                            st.rerun()
                        except Exception as e:
                            st.error(f"Kayıt Hatası Detayı: {e}")

with tab_liste:
    lotlar = get_aktif_lotlar()

    if not lotlar:
        st.info(f"**{aktif_muzayede}** kataloğunda henüz kaydedilmiş lot bulunmuyor.")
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
        mevcut_sutunlar = [k for k in sutun_haritasi.keys() if k in df.columns]
        export_df = df[mevcut_sutunlar].rename(columns=sutun_haritasi)
        
        st.dataframe(export_df, use_container_width=True)

        st.markdown("### 📤 Toplu Dışa Aktarma")
        
        temiz_ekip = "".join(c for c in aktif_ekip_kodu if c.isalnum()) or str(user_id)
        temiz_mezat = "".join(c for c in aktif_muzayede if c.isalnum()) or "Mezat1"
        klasor_yolu = f"{temiz_ekip}/{temiz_mezat}"

        # Buluttaki mevcut fotoğrafları göster
        try:
            mevcut_dosyalar = supabase.storage.from_("kapak_fotograflari").list(klasor_yolu)
            bulut_jpgler = sorted(
                [d["name"] for d in mevcut_dosyalar if d.get("name", "").endswith(".jpg")],
                key=lambda x: (int(x.split("-")[0]) if x.split("-")[0].isdigit() else 9999, x)
            )
            st.caption(f"☁️ Bulut Arşivinde Hazır Bekleyen Kapak Fotoğrafı Sayısı: **{len(bulut_jpgler)} adet** ({', '.join(bulut_jpgler[:6])}{'...' if len(bulut_jpgler) > 6 else ''})")
        except Exception as e:
            bulut_jpgler = []
            st.warning(f"Bulut klasörü okunamadı (SQL iznini çalıştırdığınızdan emin olun): {e}")

        if st.button("📦 1. Tüm Kapak Fotoğraflarını Tek ZIP Paketinde Hazırla", type="primary", use_container_width=True):
            if not bulut_jpgler:
                st.warning("Bulutta henüz kaydedilmiş kapak fotoğrafı bulunamadı. Yeni lot eklerken fotoğrafların yüklendiğinden emin olun.")
            else:
                with st.spinner(f"{len(bulut_jpgler)} adet fotoğraf paketleniyor..."):
                    try:
                        zip_buffer = io.BytesIO()
                        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
                            for d_adi in bulut_jpgler:
                                img_bytes = supabase.storage.from_("kapak_fotograflari").download(f"{klasor_yolu}/{d_adi}")
                                zf.writestr(f"Kapak_Fotograflari/{d_adi}", img_bytes)
                        
                        zip_adi = f"{ayarlar['satici_adi']}_{temiz_mezat}_kapaklar.zip"
                        supabase.storage.from_("kapak_fotograflari").upload(
                            path=f"{klasor_yolu}/{zip_adi}",
                            file=zip_buffer.getvalue(),
                            file_options={"content-type": "application/zip", "upsert": "true"}
                        )
                        public_url = supabase.storage.from_("kapak_fotograflari").get_public_url(f"{klasor_yolu}/{zip_adi}")
                        st.session_state["zip_public_url"] = public_url
                        st.session_state["hazir_zip_sayi"] = len(bulut_jpgler)
                    except Exception as e:
                        st.error(f"Fotoğraf Paketleme Hatası: {e}")

        if st.session_state.get("zip_public_url"):
            st.success(f"✅ {st.session_state['hazir_zip_sayi']} adet yüksek çözünürlüklü kapak fotoğrafı tek ZIP dosyasında hazır!")
            st.link_button(
                label="⬇️ Hazır ZIP Paketini Safari'de İndir (Uygulamadan Çıkmaz)",
                url=st.session_state["zip_public_url"],
                use_container_width=True
            )

        excel_buffer = io.BytesIO()
        with pd.ExcelWriter(excel_buffer, engine="openpyxl") as writer:
            export_df.to_excel(writer, index=False, sheet_name="Katalog")
        
        st.download_button(
            label="📥 2. Müzayede APP Uyumlu Excel (.xlsx) İndir",
            data=excel_buffer.getvalue(),
            file_name=f"{ayarlar['satici_adi']}_{temiz_mezat}_katalog.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True
        )

        csv_data = export_df.to_csv(index=False).encode("utf-8-sig")
        st.download_button(
            label="📄 CSV Olarak İndir",
            data=csv_data,
            file_name=f"{ayarlar['satici_adi']}_{temiz_mezat}_katalog.csv",
            mime="text/csv",
            use_container_width=True
        )

with tab_ayar:
    st.subheader("🗂️ Müzayede Yönetimi (Yeni Katalog / Arşiv)")
    st.info(f"Şu an aktif olan kataloğunuz: **{aktif_muzayede}**")
    
    c_mezat1, c_mezat2 = st.columns([2, 1])
    with c_mezat1:
        yeni_mezat_adi = st.text_input("Yeni Müzayede / Katalog Adı", value=f"Mezat-{datetime.now().strftime('%d-%m-%Y')}")
    with c_mezat2:
        st.write("")
        st.write("")
        if st.button("🚀 Yeni Müzayedeye Geç", type="primary", use_container_width=True):
            if yeni_mezat_adi.strip():
                try:
                    supabase.table("user_settings").update({"aktif_muzayede": yeni_mezat_adi.strip()}).eq("user_id", user_id).execute()
                    st.session_state.pop("ayarlar_cache", None)
                    st.session_state["zip_public_url"] = None
                    st.success(f"Yeni müzayede ({yeni_mezat_adi}) başlatıldı!")
                    st.rerun()
                except Exception as e:
                    st.error(f"Müzayede değiştirme hatası: {e}")

    try:
        tum_kayitlar = supabase.table("katalog_lotlari").select("muzayede_adi").eq("ekip_kodu", aktif_ekip_kodu).execute().data
        mevcut_muzayedeler = sorted(list(set([r["muzayede_adi"] for r in tum_kayitlar if r.get("muzayede_adi")])))
        if len(mevcut_muzayedeler) > 1:
            secilen_arsiv = st.selectbox("Eski Müzayede Arşivine Dön:", mevcut_muzayedeler, index=mevcut_muzayedeler.index(aktif_muzayede) if aktif_muzayede in mevcut_muzayedeler else 0)
            if secilen_arsiv != aktif_muzayede:
                if st.button(f"📂 '{secilen_arsiv}' Kataloğunu Aç"):
                    supabase.table("user_settings").update({"aktif_muzayede": secilen_arsiv}).eq("user_id", user_id).execute()
                    st.session_state.pop("ayarlar_cache", None)
                    st.session_state["zip_public_url"] = None
                    st.rerun()
    except Exception:
        pass

    with st.expander("🗑️ Eski Müzayede Fotoğraflarını Temizle (İsteğe Bağlı)"):
        st.caption("Yer açmak isterseniz sadece şu anki müzayedenin bulut fotoğraflarını silebilirsiniz:")
        if st.button("⚠️ Şu Anki Müzayedenin Bulut Fotoğraflarını Sil"):
            try:
                temiz_ekip = "".join(c for c in aktif_ekip_kodu if c.isalnum()) or str(user_id)
                temiz_mezat = "".join(c for c in aktif_muzayede if c.isalnum()) or "Mezat1"
                klasor_yolu = f"{temiz_ekip}/{temiz_mezat}"
                dosyalar = supabase.storage.from_("kapak_fotograflari").list(klasor_yolu)
                silinecekler = [f"{klasor_yolu}/{d['name']}" for d in dosyalar if d.get("name")]
                if silinecekler:
                    supabase.storage.from_("kapak_fotograflari").remove(silinecekler)
                st.session_state["zip_public_url"] = None
                st.success("Buluttaki fotoğraflar temizlendi, yer açıldı.")
            except Exception as e:
                st.error(f"Silme hatası: {e}")

    st.divider()
    st.subheader("⚙️ Mağaza, Ekip ve API Ayarları")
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
            try:
                supabase.table("user_settings").update({
                    "satici_adi": yeni_satici,
                    "ekip_kodu": yeni_ekip,
                    "gemini_api_key": yeni_api,
                    "varsayilan_komisyon": komisyon,
                    "varsayilan_komisyon_kdv": kom_kdv,
                    "varsayilan_kdv": kdv
                }).eq("user_id", user_id).execute()
                st.session_state.pop("ayarlar_cache", None)
                st.success("Ayarlarınız güncellendi!")
                st.rerun()
            except Exception as e:
                st.error(f"Ayar Kayıt Hatası: {e}")