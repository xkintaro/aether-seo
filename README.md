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
     A web tool that analyzes the technical SEO of any page.
  </p>

![Python](https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-000000?style=for-the-badge&logo=flask&logoColor=white)
![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-38B2AC?style=for-the-badge&logo=tailwind-css&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge)

  <p>
    <a href="#about">About</a> •
    <a href="#features">Features</a> •
    <a href="#tech">Tech</a> •
    <a href="#setup">Setup</a> •
    <a href="#gallery">Gallery</a> •
    <a href="#license">License</a>
  </p>

  <br />
  <br />
</div>

## <a id="about"></a> 📋 About

**Aether SEO** is a web application that audits the SEO, performance and accessibility of a web page. Enter a URL and the page is fetched, parsed and checked by a set of analyzers that run in parallel. Each step of the analysis is shown live on the screen while it runs.

When the analysis is done, a detailed report opens. It gives the page an overall score with separate scores for on-page SEO, technical SEO, performance and accessibility, and lists the critical issues first. Every analysis is run fresh, so no results are cached or reused.

## <a id="features"></a> ✨ Features

- **Scoring and critical issues**: See an overall score, the scores of each category and the most important problems at the top of the report.
- **Meta tags**: Check the length of the title and description, the canonical tag, the charset and the Open Graph and X card tags with a social preview.
- **Heading structure and content**: Review the H1 to H6 hierarchy, the match between the title and H1, the word count and the text to HTML ratio.
- **Performance**: Measure the response time and the size of the HTML, CSS and JS files, and find images that should be lazy loaded.
- **Media audit**: Find images with missing or empty alt text, legacy image and video formats and a missing favicon.
- **Accessibility**: Check ARIA attributes, roles and landmarks based on Lighthouse rules.
- **Technical SEO**: Verify the SSL certificate and its remaining days, `robots.txt`, `sitemap.xml` and hreflang tags.
- **Link health**: Find broken links, underscores in URLs and messy query parameters.
- **Interactive report**: Sort, filter and copy the links, images and files in the report tables.
- **Eco mode**: Run the analyzers one after another with fewer workers to reduce CPU usage.

## <a id="tech"></a> 🛠️ Tech

### Frontend

- `Tailwind CSS`: styling
- `JavaScript`: analysis requests and the interactive report
- `Font Awesome`: icons

### Backend

- `Python`: application language
- `Flask`: web server and routing
- `Jinja`: page templates
- `Requests`: fetching the pages and files to analyze
- `BeautifulSoup`: HTML parsing
- `lxml`: fast HTML parser

## <a id="setup"></a> 🚀 Setup

### Requirements

- **Python 3**

### Step-by-Step Installation

1. **Clone the repository**

   ```bash
   git clone https://github.com/xkintaro/aether-seo.git
   cd aether-seo
   ```

2. **Install dependencies**

   ```bash
   pip install -r requirements.txt
   ```

   On Windows you can run `install-requirements.bat` instead.

3. **Start the application**

   ```bash
   python app.py
   ```

   On Windows you can run `run.bat` instead.

Open the app at [http://127.0.0.1:7663](http://127.0.0.1:7663).

### Configuration

The application can be configured with the following environment variables.

| Variable | Default | Description |
|---|---|---|
| `HOST` | `127.0.0.1` | Address the server listens on. |
| `PORT` | `7663` | Port of the server. |
| `FLASK_DEBUG` | `false` | Enables the Werkzeug debugger. It allows running code from the browser, so never enable it on a server others can reach. |
| `ALLOW_PRIVATE_TARGETS` | `true` | Allows analyzing a site on `localhost` or a private network. Set it to `false` when the app is open to other users. Requests from the analyzed page to other internal addresses are always blocked. |
| `ECO_MODE` | `false` | Runs the analyzers one after another with fewer workers to reduce CPU usage. |

Only `http://` and `https://` URLs are accepted. URLs that contain credentials such as `user@host` are rejected.

## <a id="gallery"></a> 🖼️ Gallery

<img src="readme-assets/gallery/01.jpg" width="100%" />

<img src="readme-assets/gallery/02.jpg" width="100%" />

<img src="readme-assets/gallery/03.jpg" width="100%" />

<img src="readme-assets/gallery/04.jpg" width="100%" />

## <a id="license"></a> 📄 License

This project is licensed under the MIT License. See the [LICENSE](LICENSE) file for details.

#

<p align="center">
  <sub>❤️ Mustafa TAŞAL (kintaro)</sub>
</p>
