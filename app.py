import streamlit as st
import pandas as pd
import io
import json
from PIL import Image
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
        ekip_kodu = st.text_input("Ortak Ekip Kodu (İsteğe bağlı - aynı kodu girenler ortak listeyi görür)", key="reg_ekip")
        if st.button("Hesap Oluştur", use_container_width=True):
            try:
                res = supabase.auth.sign_up({"email": new_email, "password": new_password})
                if res.user:
                    supabase.table("user_settings").insert({
                        "user_id": res.user.id,
                        "satici_adi": satici if satici else "gezegen",
                        "workspace_id": ekip_kodu.strip() if ekip_kodu.strip() else str(res.user.id)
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
    supabase.table("user_settings").insert({"user_id": user_id, "workspace_id": str(user_id)}).execute()
    ayar_res = supabase.table("user_settings").select("*").eq("user_id", user_id).execute()
ayarlar = ayar_res.data[0]
workspace_id = ayarlar.get("workspace_id") or str(user_id)

col_baslik, col_cikis = st.columns([4, 1])
with col_baslik:
    st.subheader(f"📚 {ayarlar['satici_adi'].upper()} Katalog")
with col_cikis:
    if st.button("Çıkış"):
        supabase.auth.sign_out()
        st.session_state.user = None
        st.rerun()

tab_ekle, tab_liste, tab_ayar = st.tabs(["➕ Yeni Lot Ekle", "📋 Katalog Listem", "⚙️ Ayarlar"])

with tab_ekle:
    if not ayarlar.get("gemini_api_key"):
        st.warning("⚠️ Başlamadan önce 'Ayarlar' sekmesinden kendi Gemini API anahtarınızı kaydedin.")
    else:
        mevcut_lotlar = supabase.table("katalog_lotlari").select("order_no").eq("workspace_id", workspace_id).execute().data
        siradaki_order = len(mevcut_lotlar)
        siradaki_lot_no = f"Lot {siradaki_order + 1}"

        st.info(f"Sıradaki Kayıt: **{siradaki_lot_no}** (OrderNo: {siradaki_order})")
        
        kaynak = st.radio("Görsel Kaynağı", ["📸 Kamerayla Çek", "🖼️ Galeriden Seç"], horizontal=True)
        gorseller = []
        
        if kaynak == "📸 Kamerayla Çek":
            foto = st.camera_input("Kitap kapağı veya künye sayfasını çekin")
            if foto:
                gorseller.append(Image.open(foto))
        else:
            dosyalar = st.file_uploader("Fotoğrafları seçin (Kapak, künye, imza vb.)", type=["jpg", "jpeg", "png", "webp"], accept_multiple_files=True)
            if dosyalar:
                for d in dosyalar:
                    gorseller.append(Image.open(d))

        if gorseller:
            if st.button("✨ Yapay Zeka ile Künye Üret", type="primary", use_container_width=True):
                with st.spinner("Fotoğraflar inceleniyor ve katalog kurallarına göre yazılıyor..."):
                    try:
                        client = genai.Client(api_key=ayarlar["gemini_api_key"])
                        icerik = gorseller + [KATALOG_PROMPT]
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

            kaydet = st.form_submit_button("✅ Kataloğa Kaydet", use_container_width=True)
            if kaydet:
                if not urun_adi:
                    st.error("Lütfen Ürün Adı alanını doldurun.")
                else:
                    supabase.table("katalog_lotlari").insert({
                        "user_id": user_id,
                        "workspace_id": workspace_id,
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
                    st.session_state["taslak_ad"] = ""
                    st.session_state["taslak_aciklama"] = ""
                    st.success(f"{lot_no} başarıyla kaydedildi!")
                    st.rerun()

with tab_liste:
    lotlar_res = supabase.table("katalog_lotlari").select("*").eq("workspace_id", workspace_id).order("order_no").execute()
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

        csv_data = export_df.to_csv(index=False).encode("utf-8-sig")
        st.download_button(
            label="📄 CSV Olarak İndir",
            data=csv_data,
            file_name=f"{ayarlar['satici_adi']}_muzayede_katalog.csv",
            mime="text/csv",
            use_container_width=True
        )

with tab_ayar:
    st.subheader("Mağaza, Ekip ve API Ayarları")
    with st.form("ayar_formu"):
        yeni_satici = st.text_input("Varsayılan Satıcı Adı", value=ayarlar.get("satici_adi", "gezegen"))
        yeni_workspace = st.text_input("Ortak Ekip Kodu (Aynı kodu yazan ekip üyeleri ortak katalogda çalışır)", value=workspace_id)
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
                "workspace_id": yeni_workspace.strip() if yeni_workspace.strip() else str(user_id),
                "gemini_api_key": yeni_api,
                "varsayilan_komisyon": komisyon,
                "varsayilan_komisyon_kdv": kom_kdv,
                "varsayilan_kdv": kdv
            }).eq("user_id", user_id).execute()
            st.success("Ayarlarınız güncellendi!")
            st.rerun()