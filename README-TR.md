<a href="README.md">
  <img src="https://img.shields.io/badge/Language-English-blue?style=flat-square&logo=google-translate&logoColor=white" alt="English">
</a>
<a href="README-TR.md">
  <img src="https://img.shields.io/badge/Dil-Türkçe-red?style=flat-square&logo=google-translate&logoColor=white" alt="Türkçe">
</a>

  <br />
  <br />

<div align="center">
  <img src="static/img/logo.png" width="120" height="120" />
  <br />
  <br />

  <p>
    Akıllı ve Kapsamlı SEO Analiz Aracı
  </p>

![Python](https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-000000?style=for-the-badge&logo=flask&logoColor=white)
![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-38B2AC?style=for-the-badge&logo=tailwind-css&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge)

  <p>
    <a href="#features">Özellikler</a> •
    <a href="#technologies">Teknolojiler</a> •
    <a href="#installation">Kurulum</a> •
    <a href="#license">Lisans</a> •
    <a href="#gallery">Galeri</a>
  </p>

  <br />
  <br />
</div>

## 📋 Hakkında

**Aether SEO**, web sayfalarının performansını, erişilebilirliğini ve teknik SEO durumunu anında analiz eden modern ve güçlü bir araçtır. Python, Flask ve BeautifulSoup ile güçlendirilmiş olup, arka planda web sayfanızı milisaniyeler içinde incelerken, modern arayüzü aracılığıyla size SEO durumunuz hakkında en detaylı bilgileri sunar.

<img src="static/img/md/20260301040527976.jpg" width="100%" />

## <a id="features"></a>✨ Özellikler

### Kapsamlı Sayfa İçi (On-Page) Analiz
- **Meta Etiketleri**: Title ve Description etiket uzunlukları, eksik öğeler ve hedefleme doğruluğu.
- **Hiyerarşik Yapı**: Sayfa içi başlık yapısı (H1-H6), içerik başlığı doğruluğu ve title-H1 eşleşme kontrolleri.
- **İçerik Kalitesi**: HTML-Metin oranının ve yeterli kelime sayısının anlık tespiti.

### Performans Analizi ve Optimizasyon
- **Sunucu ve Bağlantı Hızı**: URL yanıt sürelerinin incelenmesi.
- **Asset Metrikleri**: JS, CSS ve HTML kaynaklarının boyutsal analizi.
- **Lazy-Load Tespiti**: Gecikmeli yükleme gerektiren (ekran dışı - Off-viewport) asset'lerin tespiti.

### Detaylı Medya Denetimi
- **Eksik ve Boş Etiketler**: Unutulmuş veya boş bırakılmış alt etiketine sahip görsellerin doğru şekilde uyarılması ve ayırt edilmesi.
- **Modern Format Geçişleri**: Yeni nesil görsel formatı kullanımının (WebP, AVIF gibi) tespiti.
- **Favicon Denetimi**: Eksik standart favicon'ların tespiti.
 
### Teknik SEO ve Erişilebilirlik
- **Güvenlik**: SSL sertifikası geçerliliği ve kalan gün sayısı hesaplaması.
- **A11y (Erişilebilirlik)**: ARIA etiketi uyumlulukları, rol hiyerarşileri ve taranabilirlik metriklerinin kontrolü (Lighthouse standartlarına göre).
- **Bot Yönergeleri**: `sitemap.xml` ve `robots.txt` yapılandırma eksikliklerinin tespiti.

### Benzersiz URL ve Ağ Sağlığı
- Kırık linklerin (404, 5xx) bulunması, URL'lerde alt çizgi kullanımı ve temiz olmayan parametreli link yapıları için anlık uyarılar.

## <a id="technologies"></a>🛠️ Teknolojiler

Proje, hızlı ve etkili denetim için modern teknolojiler kullanılarak oluşturulmuştur:

- **Backend:** Python 3, Flask, BeautifulSoup4, Requests, lxml
- **Frontend:** HTML5, Tailwind CSS, JavaScript, Jinja2
- **Performans:** Gelişmiş Paralel Veri İş Akışları (Thread pool, her zaman taze analiz — önbellek yok)

## <a id="installation"></a>🚀 Kurulum

1. **Depoyu Klonlayın:**
   ```bash
   git clone https://github.com/xkintaro/aether-seo.git
   cd aether-seo
   ```

2. **Bağımlılıkları Yükleyin:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Uygulamayı Başlatın:**
   ```bash
   python app.py
   ```
4. Uygulama çalışmaya başladıktan sonra, tarayıcınızda `http://127.0.0.1:7663` adresini ziyaret ederek projeyi kullanmaya başlayabilirsiniz.

### Yapılandırma (ortam değişkenleri)

| Değişken | Varsayılan | Açıklama |
|---|---|---|
| `HOST` | `127.0.0.1` | Geliştirme sunucusunun dinlediği adres. |
| `PORT` | `7663` | Geliştirme sunucusunun portu. |
| `FLASK_DEBUG` | `false` | Werkzeug hata ayıklayıcısını açar. Tarayıcıdan kod çalıştırmaya izin verdiği için başkalarının erişebildiği bir sunucuda asla açmayın. |
| `ALLOW_PRIVATE_TARGETS` | `true` | `localhost` / yerel ağdaki bir sitenin analizine izin verir (yerel geliştirme). Uygulama başka kullanıcılara açıksa `false` yapın. Analiz edilen sayfanın tetiklediği diğer iç ağ adreslerine yapılan istekler (bağlantılar, görseller, dosyalar) her zaman engellenir. |
| `ECO_MODE` | `false` | CPU kullanımını azaltmak için analizleri sırayla ve daha az iş parçacığıyla çalıştırır. |

Yalnızca `http://` ve `https://` adresleri kabul edilir; kimlik bilgisi içeren adresler (`kullanici@host`) reddedilir.

## 📄 Lisans <a id="license"></a>

Bu proje MIT Lisansı altında lisanslanmıştır. Detaylar için [LICENSE](LICENSE) dosyasını inceleyebilirsiniz.

## 🖼️ Galeri <a id="gallery"></a>

<img src="static/img/md/20260301040528101.jpg" width="100%" />

#

<img src="static/img/md/20260301040527718.jpg" width="100%" />

#

<img src="static/img/md/20260301040527847.jpg" width="100%" />

#

<p align="center">
  <sub>❤️ Developed by "Mustafa TAŞAL" (kintaro)</sub>
</p>