import streamlit as st
import pandas as pd
import io
import json
import zipfile
from PIL import Image, ImageOps
from google import genai
from google.genai import types
from supabase import create_client, Client

st.set_page_config(page_title="Gezegen Mezat Katalog", page_icon="📚", layout="centered")

SUPABASE_URL = st.secrets["SUPABASE_URL"]
SUPABASE_KEY = st.secrets["SUPABASE_KEY"]
supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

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

if "user" not in st.session_state:
    st.session_state.user = None
if "aktif_fotolar" not in st.session_state:
    st.session_state.aktif_fotolar = []
if "cam_sayac" not in st.session_state:
    st.session_state.cam_sayac = 0

def gorsel_yuksek_kalite_isle(img: Image.Image) -> bytes:
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "P"):
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=98, subsampling=0)
    return buf.getvalue()

def ai_icin_kucult(img: Image.Image) -> Image.Image:
    kopya = ImageOps.exif_transpose(img).copy()
    if kopya.mode in ("RGBA", "P"):
        kopya = kopya.convert("RGB")
    if max(kopya.size) > 1600:
        kopya.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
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
                        "ekip_kodu": ekip_kodu if ekip_kodu else str(res.user.id)
                    }).execute()
                    st.success("Hesabınız oluşturuldu! Giriş Yap sekmesinden giriş yapabilirsiniz.")
            except Exception as e:
                st.error(f"Kayıt hatası: {e}")

if not st.session_state.user:
    giris_ekrani()
    st.stop()

user_id = st.session_state.user.id
ayar_res = supabase.table("user_settings").select("*").eq("user_id", user_id).execute()
if not ayar_res.data:
    supabase.table("user_settings").insert({"user_id": user_id, "ekip_kodu": str(user_id)}).execute()
    ayar_res = supabase.table("user_settings").select("*").eq("user_id", user_id).execute()
ayarlar = ayar_res.data[0]
aktif_ekip_kodu = ayarlar.get("ekip_kodu") or str(user_id)

col_baslik, col_cikis = st.columns([4, 1])
with col_baslik:
    st.subheader(f"📚 {ayarlar['satici_adi'].upper()} Katalog")
with col_cikis:
    if st.button("Çıkış"):
        supabase.auth.sign_out()
        st.session_state.user = None
        st.query_params.clear()
        st.rerun()

tab_ekle, tab_liste, tab_ayar = st.tabs(["➕ Yeni Lot Ekle", "📋 Katalog Listem", "⚙️ Ayarlar"])

with tab_ekle:
    if not ayarlar.get("gemini_api_key"):
        st.warning("⚠️ Başlamadan önce 'Ayarlar' sekmesinden kendi Gemini API anahtarınızı kaydedin.")
    else:
        try:
            mevcut_lotlar = supabase.table("katalog_lotlari").select("order_no").eq("ekip_kodu", aktif_ekip_kodu).execute().data
        except Exception:
            mevcut_lotlar = supabase.table("katalog_lotlari").select("order_no").eq("user_id", user_id).execute().data
            
        siradaki_order = len(mevcut_lotlar)
        siradaki_sira_no = siradaki_order + 1
        siradaki_lot_no = f"Lot {siradaki_sira_no}"

        st.info(f"Sıradaki Kayıt: **{siradaki_lot_no}** (OrderNo: {siradaki_order})")
        
        kaynak = st.radio(
            "Çekim Modu", 
            ["📷 Arka Kamera (Tek Dokunuş - Yüksek Çözünürlük)", "🖥️ Tarayıcı Kamerası"], 
            horizontal=True
        )
        
        if kaynak == "📷 Arka Kamera (Tek Dokunuş - Yüksek Çözünürlük)":
            adim_etiketleri = [
                f"1. Fotoğraf: ÖN KAPAK Çek ({siradaki_sira_no}-1.jpg olacak)", 
                f"2. Fotoğraf: ARKA KAPAK Çek ({siradaki_sira_no}-2.jpg olacak)", 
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
                st.session_state.aktif_fotolar.append(Image.open(dosya))
                st.session_state.cam_sayac += 1
                st.rerun()
        else:
            foto = st.camera_input(f"Fotoğraf Çek ({len(st.session_state.aktif_fotolar)} / 4 eklendi)", key=f"web_cam_{st.session_state.cam_sayac}")
            if foto:
                if st.button("➕ Bu Fotoğrafı Lota Ekle", use_container_width=True):
                    st.session_state.aktif_fotolar.append(Image.open(foto))
                    st.session_state.cam_sayac += 1
                    st.rerun()

        if st.session_state.aktif_fotolar:
            st.markdown(f"**Bu Lot İçin Çekilen Fotoğraflar ({len(st.session_state.aktif_fotolar)} Adet):**")
            etiketler = [
                f"{siradaki_sira_no}-1 (Ön Kapak)", 
                f"{siradaki_sira_no}-2 (Arka Kapak)", 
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
                on_kapak_idx = st.selectbox(f"Ön Kapak ({siradaki_sira_no}-1.jpg)", range(len(foto_secenekleri)), format_func=lambda x: foto_secenekleri[x], index=0)
            with c_kapak2:
                varsayilan_arka = 1 if len(foto_secenekleri) > 1 else 0
                arka_kapak_idx = st.selectbox(f"Arka Kapak ({siradaki_sira_no}-2.jpg)", range(len(foto_secenekleri)), format_func=lambda x: foto_secenekleri[x], index=varsayilan_arka)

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
            satici_adi = st.text_input("Satıcı Adı", value=ayarlar.get("satici_adi", "gezegen"))
            lot_no = st.text_input("Lot No", value=siradaki_lot_no)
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
                    try:
                        veri = {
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
                        }
                        try:
                            supabase.table("katalog_lotlari").insert(veri).execute()
                        except Exception:
                            veri.pop("ekip_kodu", None)
                            supabase.table("katalog_lotlari").insert(veri).execute()

                        # Kapak fotoğraflarını kalıcı olarak Supabase Storage'a kaydet
                        lot_rakam = "".join(filter(str.isdigit, lot_no)) or str(siradaki_sira_no)
                        klasor_adi = "".join(c for c in aktif_ekip_kodu if c.isalnum()) or str(user_id)
                        
                        if len(st.session_state.aktif_fotolar) >= 1:
                            f1_bytes = gorsel_yuksek_kalite_isle(st.session_state.aktif_fotolar[on_kapak_idx])
                            supabase.storage.from_("kapak_fotograflari").upload(
                                path=f"{klasor_adi}/{lot_rakam}-1.jpg",
                                file=f1_bytes,
                                file_options={"content-type": "image/jpeg", "upsert": "true"}
                            )
                        if len(st.session_state.aktif_fotolar) >= 2:
                            f2_bytes = gorsel_yuksek_kalite_isle(st.session_state.aktif_fotolar[arka_kapak_idx])
                            supabase.storage.from_("kapak_fotograflari").upload(
                                path=f"{klasor_adi}/{lot_rakam}-2.jpg",
                                file=f2_bytes,
                                file_options={"content-type": "image/jpeg", "upsert": "true"}
                            )

                        st.session_state["taslak_ad"] = ""
                        st.session_state["taslak_aciklama"] = ""
                        st.session_state.aktif_fotolar = []
                        st.session_state.cam_sayac += 1
                        st.success(f"{lot_no} ve kapak fotoğrafları ({lot_rakam}-1.jpg, {lot_rakam}-2.jpg) başarıyla kaydedildi!")
                        st.rerun()
                    except Exception as e:
                        st.error(f"Kayıt Hatası Detayı: {e}")

with tab_liste:
    try:
        lotlar_res = supabase.table("katalog_lotlari").select("*").eq("ekip_kodu", aktif_ekip_kodu).order("order_no").execute()
    except Exception:
        lotlar_res = supabase.table("katalog_lotlari").select("*").eq("user_id", user_id).order("order_no").execute()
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
        mevcut_sutunlar = [k for k in sutun_haritasi.keys() if k in df.columns]
        export_df = df[mevcut_sutunlar].rename(columns=sutun_haritasi)
        
        st.dataframe(export_df, use_container_width=True)

        st.markdown("### 📤 Toplu Dışa Aktarma")
        st.caption("Tüm işiniz bittiğinde tek seferde Excel tablonuzu ve bulutta biriken tüm kapak fotoğraflarını indirebilirsiniz.")

        excel_buffer = io.BytesIO()
        with pd.ExcelWriter(excel_buffer, engine="openpyxl") as writer:
            export_df.to_excel(writer, index=False, sheet_name="Katalog")
        
        st.download_button(
            label="📥 1. Müzayede APP Uyumlu Excel (.xlsx) İndir",
            data=excel_buffer.getvalue(),
            file_name=f"{ayarlar['satici_adi']}_muzayede_katalog.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True
        )

        # Buluttaki tüm fotoğrafları tek ZIP paketinde birleştirme
        klasor_adi = "".join(c for c in aktif_ekip_kodu if c.isalnum()) or str(user_id)
        if st.button("📦 2. Tüm Kapak Fotoğraflarını Tek ZIP Paketinde Hazırla", use_container_width=True):
            with st.spinner("Buluttaki tüm yüksek çözünürlüklü kapak fotoğrafları paketleniyor..."):
                try:
                    dosya_listesi = supabase.storage.from_("kapak_fotograflari").list(klasor_adi)
                    gecerli_dosyalar = [d["name"] for d in dosya_listesi if d.get("name", "").endswith(".jpg")]
                    
                    if not gecerli_dosyalar:
                        st.warning("Bulutta henüz kaydedilmiş kapak fotoğrafı bulunamadı.")
                    else:
                        zip_buffer = io.BytesIO()
                        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
                            for d_adi in sorted(gecerli_dosyalar):
                                img_bytes = supabase.storage.from_("kapak_fotograflari").download(f"{klasor_adi}/{d_adi}")
                                zf.writestr(f"Kapak_Fotograflari/{d_adi}", img_bytes)
                        st.session_state["hazir_zip_data"] = zip_buffer.getvalue()
                        st.session_state["hazir_zip_sayi"] = len(gecerli_dosyalar)
                except Exception as e:
                    st.error(f"Fotoğraf Paketleme Hatası: {e}")

        if st.session_state.get("hazir_zip_data"):
            st.download_button(
                label=f"⬇️ Hazır! Tüm Kapakları İndir ({st.session_state['hazir_zip_sayi']} Fotoğraf - .ZIP)",
                data=st.session_state["hazir_zip_data"],
                file_name=f"{ayarlar['satici_adi']}_tum_kapaklar.zip",
                mime="application/zip",
                type="primary",
                use_container_width=True
            )

        csv_data = export_df.to_csv(index=False).encode("utf-8-sig")
        st.download_button(
            label="📄 CSV Olarak İndir",
            data=csv_data,
            file_name=f"{ayarlar['satici_adi']}_muzayede_katalog.csv",
            mime="text/csv",
            use_container_width=True
        )

        st.info("💡 **iPhone'da Geri Dönme İpucu:** ZIP dosyasını açtıktan sonra uygulamaya dönmek için ekranın sağ üstündeki **Bitti** yazısına dokunun veya parmağınızı ekranın en sol kenarından sağa kaydırın. Dilerseniz bu sayfayı bilgisayardan açıp ZIP dosyasını doğrudan masaüstünüze de indirebilirsiniz.")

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
            try:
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
            except Exception as e:
                st.error(f"Ayar Kayıt Hatası: {e}")