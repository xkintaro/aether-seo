<a href="README.md">
  <img src="https://img.shields.io/badge/Language-English-blue?style=flat-square&logo=google-translate&logoColor=white" alt="English">
</a>
<a href="README-TR.md">
  <img src="https://img.shields.io/badge/Language-Türkçe-red?style=flat-square&logo=google-translate&logoColor=white" alt="Türkçe">
</a>

  <br />
  <br />

<div align="center">
  <img src="readme-assets/readme-logo.png" width="120" height="120" />
  <br />
  <br />

  <p>
     Herhangi bir sayfanın teknik SEO durumunu analiz eden bir web aracı.
  </p>

![Python](https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-000000?style=for-the-badge&logo=flask&logoColor=white)
![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-38B2AC?style=for-the-badge&logo=tailwind-css&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge)

  <p>
    <a href="#about">Hakkında</a> •
    <a href="#features">Özellikler</a> •
    <a href="#tech">Teknolojiler</a> •
    <a href="#setup">Kurulum</a> •
    <a href="#gallery">Galeri</a> •
    <a href="#license">Lisans</a>
  </p>

  <br />
  <br />
</div>

## <a id="about"></a> 📋 Hakkında

**Aether SEO**, bir web sayfasının SEO, performans ve erişilebilirlik durumunu denetleyen bir web uygulamasıdır. Bir adres girdiğinizde sayfa indirilir, ayrıştırılır ve paralel çalışan bir dizi analizci tarafından incelenir. Analizin her adımı, çalışırken ekranda canlı olarak gösterilir.

Analiz tamamlandığında ayrıntılı bir rapor açılır. Rapor, sayfaya genel bir puanın yanında sayfa içi SEO, teknik SEO, performans ve erişilebilirlik için ayrı puanlar verir ve kritik sorunları en başta listeler. Her analiz baştan çalıştırılır, yani hiçbir sonuç önbelleğe alınmaz ya da yeniden kullanılmaz.

## <a id="features"></a> ✨ Özellikler

- **Puanlama ve kritik sorunlar**: Genel puanı, her kategorinin puanını ve en önemli sorunları raporun en üstünde görün.
- **Meta etiketleri**: Başlık ve açıklama uzunluklarını, canonical etiketini, karakter kümesini ve Open Graph ile X kart etiketlerini sosyal önizlemeyle birlikte kontrol edin.
- **Başlık yapısı ve içerik**: H1'den H6'ya başlık hiyerarşisini, başlık ile H1 uyumunu, kelime sayısını ve metin ile HTML oranını inceleyin.
- **Performans**: Yanıt süresini ve HTML, CSS ile JS dosyalarının boyutunu ölçün, gecikmeli yüklenmesi gereken görselleri bulun.
- **Medya denetimi**: Alt metni eksik ya da boş görselleri, eski görsel ve video biçimlerini ve eksik favicon'u bulun.
- **Erişilebilirlik**: ARIA özniteliklerini, rolleri ve yer işaretlerini Lighthouse kurallarına göre kontrol edin.
- **Teknik SEO**: SSL sertifikasını ve kalan gün sayısını, `robots.txt`, `sitemap.xml` dosyalarını ve hreflang etiketlerini doğrulayın.
- **Bağlantı sağlığı**: Kırık bağlantıları, adreslerdeki alt çizgileri ve dağınık sorgu parametrelerini bulun.
- **Etkileşimli rapor**: Rapordaki bağlantı, görsel ve dosya tablolarını sıralayın, filtreleyin ve kopyalayın.
- **Eko mod**: CPU kullanımını azaltmak için analizcileri sırayla ve daha az iş parçacığıyla çalıştırın.

## <a id="tech"></a> 🛠️ Teknolojiler

### Frontend

- `Tailwind CSS`: stil
- `JavaScript`: analiz istekleri ve etkileşimli rapor
- `Font Awesome`: simgeler

### Backend

- `Python`: uygulama dili
- `Flask`: web sunucusu ve yönlendirme
- `Jinja`: sayfa şablonları
- `Requests`: analiz edilecek sayfaları ve dosyaları çekme
- `BeautifulSoup`: HTML ayrıştırma
- `lxml`: hızlı HTML ayrıştırıcı

## <a id="setup"></a> 🚀 Kurulum

### Gereksinimler

- **Python 3**

### Adım Adım Kurulum

1. **Depoyu klonlayın**

   ```bash
   git clone https://github.com/xkintaro/aether-seo.git
   cd aether-seo
   ```

2. **Bağımlılıkları yükleyin**

   ```bash
   pip install -r requirements.txt
   ```

   Windows'ta bunun yerine `install-requirements.bat` dosyasını çalıştırabilirsiniz.

3. **Uygulamayı başlatın**

   ```bash
   python app.py
   ```

   Windows'ta bunun yerine `run.bat` dosyasını çalıştırabilirsiniz.

Uygulamayı şu adreste açın: [http://127.0.0.1:7663](http://127.0.0.1:7663).

### Yapılandırma

Uygulama aşağıdaki ortam değişkenleriyle yapılandırılabilir.

| Değişken | Varsayılan | Açıklama |
|---|---|---|
| `HOST` | `127.0.0.1` | Sunucunun dinlediği adres. |
| `PORT` | `7663` | Sunucunun portu. |
| `FLASK_DEBUG` | `false` | Werkzeug hata ayıklayıcısını açar. Tarayıcıdan kod çalıştırmaya izin verdiği için başkalarının erişebildiği bir sunucuda asla açmayın. |
| `ALLOW_PRIVATE_TARGETS` | `true` | `localhost` veya yerel ağdaki bir sitenin analiz edilmesine izin verir. Uygulama başka kullanıcılara açıksa `false` yapın. Analiz edilen sayfadan diğer iç ağ adreslerine yapılan istekler her zaman engellenir. |
| `ECO_MODE` | `false` | CPU kullanımını azaltmak için analizcileri sırayla ve daha az iş parçacığıyla çalıştırır. |

Yalnızca `http://` ve `https://` adresleri kabul edilir. `kullanici@host` gibi kimlik bilgisi içeren adresler reddedilir.

## <a id="gallery"></a> 🖼️ Galeri

<img src="readme-assets/gallery/01.jpg" width="100%" />

<img src="readme-assets/gallery/02.jpg" width="100%" />

<img src="readme-assets/gallery/03.jpg" width="100%" />

<img src="readme-assets/gallery/04.jpg" width="100%" />

## <a id="license"></a> 📄 Lisans

Bu proje MIT Lisansı altında lisanslanmıştır. Detaylar için [LICENSE](LICENSE) dosyasına bakabilirsiniz.

#

<p align="center">
  <sub>❤️ Mustafa TAŞAL (kintaro)</sub>
</p>
