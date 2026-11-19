from bs4 import BeautifulSoup, NavigableString, Tag
from bs4.element import Comment, CData, ProcessingInstruction, Declaration, Doctype
from collections import Counter, defaultdict
from itertools import islice
import re
import config
LANDMARK_ROLES = config.LANDMARK_ROLES
WIDGET_ROLES = config.WIDGET_ROLES
STRUCTURE_ROLES = config.STRUCTURE_ROLES
MUST_HAVE_ACCESSIBLE_NAME = config.MUST_HAVE_ACCESSIBLE_NAME
INTERACTIVE_ELEMENTS = config.INTERACTIVE_ELEMENTS
ARIA_ATTRIBUTES = config.ARIA_ATTRIBUTES

_WS_RE = re.compile(r'\s+')
_NON_TEXT_STRINGS = (Comment, CData, ProcessingInstruction, Declaration, Doctype)
_SPACE = object()
# Content of these elements is inert / not rendered (scripting enabled), so it is not analysed.
INERT_CONTAINERS = ('template', 'noscript')
NAME_SKIP_TAGS = frozenset({'script', 'style', 'template', 'noscript', 'head', 'title'})
INLINE_TAGS = frozenset({'a', 'abbr', 'b', 'bdi', 'bdo', 'cite', 'code', 'data', 'dfn', 'em', 'i',
                         'kbd', 'mark', 'q', 's', 'samp', 'small', 'span', 'strong', 'sub', 'sup',
                         'time', 'u', 'var', 'wbr', 'font', 'label'})
SECTIONING_FOR_HEADER_FOOTER = ['article', 'aside', 'main', 'nav', 'section']
BUTTON_INPUT_TYPES = frozenset({'button', 'submit', 'reset'})
NON_LABELABLE_INPUT_TYPES = frozenset({'hidden', 'submit', 'button', 'reset', 'image'})
GENERIC_ALT_TEXTS = frozenset({'image', 'img', 'photo', 'picture', 'resim', 'görsel', 'foto',
                               'fotoğraf', 'graphic', 'icon', 'pic', 'untitled'})
GENERIC_LINK_TEXTS = frozenset({
    'click here', 'read more', 'learn more', 'tıklayın', 'devamı', 'daha fazla', 'buraya tıklayın',
    'here', 'click', 'more', 'link', 'this link', 'continue reading', 'details', 'more info',
    'buraya', 'tıkla', 'tıklayınız', 'detay', 'detaylar', 'devamını oku', 'devamını gör', 'incele'
})
NEW_TAB_HINTS = ('new tab', 'new window', 'yeni sekme', 'yeni pencere', 'external')
SKIP_LINK_HREFS = frozenset({'#main', '#content', '#main-content', '#maincontent', '#skip', '#icerik'})
_SKIP_LINK_RE = re.compile(r'skip|jump to|atla|içeriğe|ana içerik|main content', re.I)
_IMAGE_FILE_RE = re.compile(r'^[\w\-. ]+\.(?:jpe?g|png|gif|webp|avif|svg|bmp|tiff?)$', re.I)
_OUTLINE_NONE_RE = re.compile(r'outline(?:-style)?\s*:\s*(?:none|0(?:px)?)\s*(?:!important\s*)?(?:;|}|$)', re.I)
_FONT_SIZE_RE = re.compile(r'(?<![-\w])font-size\s*:\s*(\d*\.?\d+)\s*(px|em|rem|pt)\b', re.I)
_DIMENSION_RE = re.compile(r'(?<![-\w])(width|height)\s*:\s*(\d*\.?\d+)\s*px\b', re.I)
_COLOR_PROP_RE = re.compile(r'(?<![-\w])color\s*:', re.I)
_LANG_RE = re.compile(r'^(?:[a-z]{2,3}|[xi])(?:-[a-z0-9]{1,8})*$', re.I)
_RGB_RE = re.compile(r'^rgba?\(\s*([\d.]+%?)[\s,]+([\d.]+%?)[\s,]+([\d.]+%?)(?:\s*[,/]\s*([\d.]+%?))?\s*\)$')
_PUNCT_RE = re.compile(r'[^\w\s]+')
_NAMED_COLORS = {
    'black': (0, 0, 0), 'white': (255, 255, 255), 'red': (255, 0, 0), 'green': (0, 128, 0),
    'blue': (0, 0, 255), 'yellow': (255, 255, 0), 'gray': (128, 128, 128), 'grey': (128, 128, 128),
    'silver': (192, 192, 192), 'maroon': (128, 0, 0), 'navy': (0, 0, 128), 'purple': (128, 0, 128),
    'teal': (0, 128, 128), 'olive': (128, 128, 0), 'orange': (255, 165, 0), 'lime': (0, 255, 0),
    'aqua': (0, 255, 255), 'cyan': (0, 255, 255), 'fuchsia': (255, 0, 255), 'magenta': (255, 0, 255),
    'lightgray': (211, 211, 211), 'lightgrey': (211, 211, 211), 'darkgray': (169, 169, 169),
    'darkgrey': (169, 169, 169), 'gainsboro': (220, 220, 220), 'whitesmoke': (245, 245, 245)
}


def _attr(el, name: str) -> str:
    """Attribute value as a string (BeautifulSoup returns lists for class/rel/accesskey...)."""
    value = el.get(name)
    if value is None:
        return ''
    if isinstance(value, (list, tuple)):
        return ' '.join(value)
    return str(value)


def _collapse(text: str) -> str:
    return _WS_RE.sub(' ', text or '').strip()


def _role(el) -> str:
    tokens = _attr(el, 'role').strip().lower().split()
    return tokens[0] if tokens else ''


def _is_true(el, name: str) -> bool:
    return _attr(el, name).strip().lower() == 'true'


def _tabindex(el):
    value = _attr(el, 'tabindex').strip()
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _style_props(el) -> dict:
    props = {}
    for decl in _attr(el, 'style').split(';'):
        if ':' in decl:
            key, _, value = decl.partition(':')
            props[key.strip().lower()] = value.strip().lower()
    return props


def _parse_color(value: str):
    value = (value or '').replace('!important', '').strip().lower()
    if not value:
        return None
    if value.startswith('#'):
        h = value[1:]
        if len(h) in (3, 4):
            h = ''.join(c * 2 for c in h)
        if len(h) == 8:
            if h[6:] != 'ff':
                return None  # translucent: real colour depends on what is behind it
            h = h[:6]
        if len(h) != 6:
            return None
        try:
            return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            return None
    m = _RGB_RE.match(value)
    if m:
        def channel(v):
            return float(v[:-1]) * 2.55 if v.endswith('%') else float(v)
        alpha = m.group(4)
        if alpha is not None:
            a = float(alpha[:-1]) / 100 if alpha.endswith('%') else float(alpha)
            if a < 1:
                return None
        return tuple(max(0.0, min(255.0, channel(m.group(i)))) for i in (1, 2, 3))
    return _NAMED_COLORS.get(value)


def _luminance(rgb) -> float:
    def lin(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def _contrast_ratio(fg, bg) -> float:
    l1, l2 = _luminance(fg), _luminance(bg)
    if l1 < l2:
        l1, l2 = l2, l1
    return (l1 + 0.05) / (l2 + 0.05)


def _normalize_phrase(text: str) -> str:
    return _collapse(_PUNCT_RE.sub(' ', (text or '').replace('İ', 'i').lower()))


class AccessibilityAnalyzer:
    def __init__(self, soup: BeautifulSoup, base_url: str, cached_elements: dict = None):
        self.soup = soup
        self.base_url = base_url
        self.issues = []
        self.warnings = []
        self._hidden_memo = {}
        self._cache_elements(cached_elements)
    def _cache_elements(self, cached_elements: dict = None):
        # One full traversal; every check below filters these lists instead of re-scanning
        # the document. Nothing here (or anywhere in this class) mutates the shared soup.
        all_tags = self.soup.find_all(True)
        inert = set()
        for el in all_tags:
            if el.name in INERT_CONTAINERS and id(el) not in inert:
                inert.update(id(d) for d in el.descendants if isinstance(d, Tag))
        self._inert = inert
        self._all_tags = [el for el in all_tags if id(el) not in inert]
        self._by_tag = defaultdict(list)
        self._ids = {}
        self._id_counts = Counter()
        self._labels_for = defaultdict(list)
        for el in self._all_tags:
            self._by_tag[el.name].append(el)
            el_id = el.get('id')
            if isinstance(el_id, str) and el_id:
                self._id_counts[el_id] += 1
                self._ids.setdefault(el_id, el)
            if el.name == 'label':
                label_for = _attr(el, 'for').strip()
                if label_for:
                    self._labels_for[label_for].append(el)
        cached = cached_elements or {}
        def pick(key, names):
            # Note: dict.get(key, default) would evaluate the default find_all eagerly.
            elements = cached.get(key)
            if elements is None:
                names = {names} if isinstance(names, str) else set(names)
                return [el for el in self._all_tags if el.name in names]
            return [el for el in elements if id(el) not in inert]
        self._images = pick('images', 'img')
        self._links = pick('links', 'a')
        if cached.get('links') is None:
            self._links = [a for a in self._links if a.has_attr('href')]
        self._headings = pick('headings', ['h1', 'h2', 'h3', 'h4', 'h5', 'h6'])
        self._videos = pick('videos', 'video')
        self._audios = pick('audios', 'audio')
        self._iframes = pick('iframes', 'iframe')
        self._svgs = pick('svgs', 'svg')
        self._buttons = pick('buttons', 'button')
        self._inputs = pick('inputs', ['input', 'select', 'textarea'])
        self._forms = pick('forms', 'form')
        self._tables = pick('tables', 'table')
    def analyze(self) -> dict:
        aria_usage = self._analyze_aria_usage()
        landmarks = self._analyze_landmarks()
        images = self._analyze_images()
        forms = self._analyze_forms()
        interactive = self._analyze_interactive_elements()
        headings = self._analyze_heading_structure()
        links = self._analyze_links()
        focus = self._analyze_focus_management()
        contrast = self._analyze_contrast_hints()
        language = self._analyze_language()
        tables = self._analyze_tables()
        media = self._analyze_media_accessibility()
        keyboard = self._analyze_keyboard_accessibility()
        live_regions = self._analyze_live_regions()
        page_structure = self._analyze_page_structure()
        semantic = self._analyze_semantic_html()
        touch_targets = self._analyze_touch_targets()
        text_alternatives = self._analyze_text_alternatives()
        timing = self._analyze_timing_controls()
        warning_count = len(self.warnings)
        error_count = len(self.issues)
        total_checks = error_count + warning_count
        score_data = self._calculate_weighted_score(
            images, forms, interactive, aria_usage, headings, links, language, keyboard
        )
        score = score_data['total_score']
        breakdown = score_data['breakdown']
        if score >= 95 and error_count == 0:
            grade = 'A+'
        elif score >= 90 and error_count == 0:
            grade = 'A'
        elif score >= 80 and error_count <= 1:
            grade = 'B+'
        elif score >= 70:
            grade = 'B'
        elif score >= 60:
            grade = 'C+'
        elif score >= 50:
            grade = 'C'
        elif score >= 40:
            grade = 'D'
        else:
            grade = 'F'
        if error_count > 5:
            status = 'error'
        elif error_count > 2 or warning_count > 5:
            status = 'warning'
        else:
            status = 'success'
        return {
            'score': score,
            'grade': grade,
            'status': status,
            'aria_usage': aria_usage,
            'landmarks': landmarks,
            'images': images,
            'forms': forms,
            'interactive': interactive,
            'headings': headings,
            'links': links,
            'focus': focus,
            'contrast': contrast,
            'language': language,
            'tables': tables,
            'media': media,
            'score_breakdown': breakdown,
            'keyboard': keyboard,
            'live_regions': live_regions,
            'page_structure': page_structure,
            'semantic': semantic,
            'touch_targets': touch_targets,
            'text_alternatives': text_alternatives,
            'timing': timing,
            'issues': self.issues,
            'warnings': self.warnings,
            'empty_alt_images': images.get('empty_alt_images', []),
            'summary': {
                'total_checks': total_checks,
                'passed': 0,
                'warnings': warning_count,
                'errors': error_count,
                'wcag_level': self._determine_wcag_level(error_count, warning_count)
            }
        }
    def _determine_wcag_level(self, errors: int, warnings: int) -> str:
        if errors == 0 and warnings <= 2:
            return 'AAA'
        elif errors <= 2 and warnings <= 5:
            return 'AA'
        elif errors <= 5:
            return 'A'
        return 'Non-compliant'
    # ------------------------------------------------------------------ helpers
    def _add(self, bucket: list, severity: str, category: str, element, issue: str, fix: str):
        entry = {'type': severity, 'category': category}
        if isinstance(element, Tag):
            details = self._get_element_details(element)
            entry['element'] = details['selector']
            entry['snippet'] = details['snippet']
        else:
            entry['element'] = element
        entry['issue'] = issue
        entry['fix'] = fix
        bucket.append(entry)
    def _error(self, category, element, issue, fix):
        self._add(self.issues, 'error', category, element, issue, fix)
    def _warn(self, category, element, issue, fix):
        self._add(self.warnings, 'warning', category, element, issue, fix)
    @staticmethod
    def _simple_selector(element, first_class_only=False) -> str:
        selector = element.name
        el_id = _attr(element, 'id').strip()
        classes = [c for c in (element.get('class') or []) if c]
        if el_id:
            selector += f"#{el_id}"
        elif classes:
            selector += '.' + (classes[0] if first_class_only else '.'.join(classes))
        return selector
    def _get_element_details(self, element) -> dict:
        if isinstance(element, str):
            return {'selector': element, 'snippet': None}
        selector = self._simple_selector(element)
        parent = element.parent
        if isinstance(parent, Tag) and parent.name != '[document]':
            selector = f"{self._simple_selector(parent, first_class_only=True)} > {selector}"
        # Plain string; the template escapes it. Avoid serialising huge subtrees just to
        # throw the result away: only small elements are rendered in full.
        snippet = None
        if len(list(islice(element.descendants, 41))) <= 40:
            full = str(element)
            if len(full) <= 150:
                snippet = full
        if snippet is None:
            attrs = ' '.join(f'{k}="{v}"' if isinstance(v, str) else f'{k}="{" ".join(v)}"'
                             for k, v in element.attrs.items())
            snippet = f"<{element.name}{' ' + attrs if attrs else ''}>...</{element.name}>"
            if len(snippet) > 150:
                snippet = snippet[:147] + "..."
        return {
            'selector': selector,
            'snippet': snippet
        }
    @staticmethod
    def _self_hidden(el) -> bool:
        if el.has_attr('hidden') or _is_true(el, 'aria-hidden'):
            return True
        if el.name in INERT_CONTAINERS:
            return True
        if el.name == 'input' and _attr(el, 'type').strip().lower() == 'hidden':
            return True
        if el.has_attr('style'):
            props = _style_props(el)
            if props.get('display', '').startswith('none') or props.get('visibility', '').startswith('hidden'):
                return True
        return False
    def _is_hidden(self, el) -> bool:
        """True if the element or an ancestor is hidden from assistive technology (memoised)."""
        memo = self._hidden_memo
        chain = []
        node = el
        state = False
        while isinstance(node, Tag) and node.name != '[document]':
            key = id(node)
            if key in memo:
                state = memo[key]
                break
            chain.append(node)
            node = node.parent
        for node in reversed(chain):
            state = state or self._self_hidden(node)
            memo[id(node)] = state
        return memo.get(id(el), state)
    def _is_focusable(self, el) -> bool:
        """Natively focusable or focusable through tabindex (including tabindex=-1)."""
        if _tabindex(el) is not None:
            return True
        name = el.name
        if name in ('button', 'select', 'textarea', 'input'):
            return not el.has_attr('disabled') and not (
                name == 'input' and _attr(el, 'type').strip().lower() == 'hidden')
        if name in ('a', 'area'):
            return el.has_attr('href')
        if name in ('iframe', 'summary'):
            return True
        if name in ('audio', 'video'):
            return el.has_attr('controls')
        editable = _attr(el, 'contenteditable').strip().lower()
        return el.has_attr('contenteditable') and editable != 'false'
    def _is_tabbable(self, el) -> bool:
        """Reachable with the Tab key (tabindex=-1 removes an element from the tab order)."""
        tabindex = _tabindex(el)
        if tabindex is not None:
            return tabindex >= 0
        return self._is_focusable(el)
    def _subtree_text(self, el) -> str:
        """Text alternative of an element's content (accname 'name from content'):
        text nodes, img alt, svg <title>, descendant aria-label; aria-hidden/hidden excluded."""
        parts = []
        stack = list(reversed(el.contents))
        while stack:
            node = stack.pop()
            if node is _SPACE:
                parts.append(' ')
            elif isinstance(node, Tag):
                if node.name in NAME_SKIP_TAGS or self._self_hidden(node):
                    continue
                label = _attr(node, 'aria-label').strip()
                if label:
                    parts.append(f' {label} ')
                elif node.name == 'img' or (node.name == 'input' and _attr(node, 'type').strip().lower() == 'image'):
                    parts.append(f" {_attr(node, 'alt').strip()} ")
                elif node.name == 'svg':
                    title = node.find('title', recursive=False)
                    if title:
                        parts.append(f' {title.get_text()} ')
                else:
                    inline = node.name in INLINE_TAGS
                    if not inline:
                        parts.append(' ')
                        stack.append(_SPACE)
                    stack.extend(reversed(node.contents))
            elif isinstance(node, NavigableString) and not isinstance(node, _NON_TEXT_STRINGS):
                parts.append(str(node))
        return _collapse(''.join(parts))
    def _labelledby_text(self, el) -> str:
        texts = []
        for ref in _attr(el, 'aria-labelledby').split():
            target = self._ids.get(ref)
            if target is not None and target is not el:
                # Referenced content counts even when the referenced element is hidden.
                texts.append(_attr(target, 'aria-label').strip() or self._subtree_text(target))
        return _collapse(' '.join(texts))
    def _label_text(self, el) -> str:
        """Name from aria-labelledby / aria-label only (used for landmarks, regions, forms)."""
        return self._labelledby_text(el) or _attr(el, 'aria-label').strip()
    def _accessible_name(self, el, use_placeholder: bool = True) -> str:
        """Simplified W3C accessible name computation (accname 1.2 / HTML-AAM)."""
        name = self._labelledby_text(el)
        if name:
            return name
        name = _attr(el, 'aria-label').strip()
        if name:
            return name
        tag = el.name
        if tag in ('input', 'select', 'textarea'):
            input_type = _attr(el, 'type').strip().lower() if tag == 'input' else ''
            if input_type in BUTTON_INPUT_TYPES:
                value = _attr(el, 'value').strip()
                if value:
                    return value
                if input_type in ('submit', 'reset'):
                    return input_type.capitalize()  # browsers supply a default label
                return _attr(el, 'title').strip()
            if input_type == 'image':
                return _attr(el, 'alt').strip() or _attr(el, 'title').strip()
            labels = []
            el_id = _attr(el, 'id')
            if el_id:
                labels.extend(self._labels_for.get(el_id, []))
            wrapping = el.find_parent('label')
            # Identity check: bs4 Tag equality compares markup, not identity.
            if wrapping is not None and all(wrapping is not lbl for lbl in labels):
                labels.append(wrapping)
            text = _collapse(' '.join(self._subtree_text(lbl) for lbl in labels))
            if text:
                return text
            title = _attr(el, 'title').strip()
            if title:
                return title
            return _attr(el, 'placeholder').strip() if use_placeholder else ''
        if tag == 'img':
            return _attr(el, 'alt').strip() or _attr(el, 'title').strip()
        if tag == 'svg':
            title = el.find('title', recursive=False)
            return (_collapse(title.get_text()) if title else '') or _attr(el, 'title').strip()
        if tag in ('iframe', 'table', 'section', 'form', 'nav', 'main', 'aside'):
            return _attr(el, 'title').strip()
        return self._subtree_text(el) or _attr(el, 'title').strip()
    # ------------------------------------------------------------------ checks
    def _analyze_aria_usage(self) -> dict:
        aria_elements = []
        aria_counts = Counter()
        role_counts = Counter()
        for element in self._all_tags:
            if not element.attrs:
                continue
            role = _attr(element, 'role').strip()
            aria_attrs = {}
            for attr in element.attrs:
                if attr.startswith('aria-'):
                    aria_attrs[attr] = element.get(attr)
                    aria_counts[attr] += 1
            if role:
                role_counts[role] += 1
                aria_attrs['role'] = role
            if aria_attrs:
                aria_elements.append((element, aria_attrs))
        self._check_aria_misuses()
        return {
            'total_aria_elements': len(aria_elements),
            'aria_attribute_counts': dict(aria_counts.most_common(10)),
            'role_counts': dict(role_counts.most_common(10)),
            # get_text() only for the sample that is displayed (it is costly on big containers).
            'elements': [
                {'tag': el.name, 'attributes': attrs, 'text': el.get_text()[:50]}
                for el, attrs in aria_elements[:15]
            ],
            'has_aria': len(aria_elements) > 0
        }
    def _check_aria_misuses(self):
        # aria-hidden="true" on (or containing) keyboard-focusable content (axe: aria-hidden-focus).
        for elem in self._all_tags:
            if not _is_true(elem, 'aria-hidden'):
                continue
            parent = elem.parent
            if isinstance(parent, Tag) and self._is_hidden(parent):
                continue  # reported (or not applicable) at the outermost hidden ancestor
            candidates = [elem] + [d for d in elem.descendants if isinstance(d, Tag)]
            focusable = next((c for c in candidates
                              if self._is_tabbable(c) and not c.has_attr('hidden')
                              and not c.has_attr('disabled')), None)
            if focusable is not None:
                self._error('ARIA', focusable, 'aria-hidden="true" on focusable element',
                            'Do not hide focusable elements with aria-hidden')
        for btn in self._all_tags:
            if _role(btn) != 'button' or btn.name in ('button', 'input'):
                continue
            if not self._is_tabbable(btn) and not self._is_hidden(btn):
                self._error('ARIA', btn, 'role="button" without keyboard access',
                            'Add tabindex="0" or use <button>')
        for elem in self._all_tags:
            # aria-label is prohibited on generic elements without a role (ARIA 1.2).
            if (elem.name in ('div', 'span', 'p') and _attr(elem, 'aria-label').strip()
                    and not _attr(elem, 'role').strip() and _tabindex(elem) is None):
                self._warn('ARIA', elem, 'aria-label on non-interactive element',
                           'Add an appropriate role or tabindex')
        for btn in self._buttons:
            if _role(btn) == 'button':
                self._warn('ARIA', btn, 'Unnecessary role="button"', '<button> already has button role')
        # ID references that point nowhere, or to a duplicated id (ambiguous target).
        for elem in self._all_tags:
            for attr in ('aria-labelledby', 'aria-describedby'):
                refs = _attr(elem, attr).split()
                if not refs:
                    continue
                missing = [r for r in refs if r not in self._ids]
                duplicated = [r for r in refs if self._id_counts.get(r, 0) > 1]
                if missing:
                    self._warn('ARIA', elem, f'{attr} references missing id: {", ".join(missing)}',
                               'Reference an existing element id')
                if duplicated:
                    self._warn('ARIA', elem, f'{attr} references duplicate id: {", ".join(duplicated)}',
                               'Make referenced ids unique')
        for label_for, labels in self._labels_for.items():
            if self._id_counts.get(label_for, 0) > 1:
                self._warn('ARIA', labels[0], f'<label for="{label_for}"> references a duplicate id',
                           'Make referenced ids unique')
    def _analyze_landmarks(self) -> dict:
        landmarks = {
            'main': [], 'navigation': [], 'banner': [], 'contentinfo': [],
            'complementary': [], 'search': [], 'form': [], 'region': []
        }
        tag_to_landmark = {
            'main': 'main', 'nav': 'navigation',
            'aside': 'complementary', 'search': 'search'
        }
        for el in self._all_tags:
            role = _role(el)
            if role:
                # An explicit role overrides the implicit one (e.g. <nav role="presentation">).
                if role in landmarks:
                    landmarks[role].append({'tag': el.name, 'label': self._label_text(el)})
                continue
            name = el.name
            if name in tag_to_landmark:
                landmarks[tag_to_landmark[name]].append({'tag': name, 'label': self._label_text(el)})
            elif name == 'header':
                if not el.find_parent(SECTIONING_FOR_HEADER_FOOTER):
                    landmarks['banner'].append({'tag': 'header', 'label': self._label_text(el)})
            elif name == 'footer':
                if not el.find_parent(SECTIONING_FOR_HEADER_FOOTER):
                    landmarks['contentinfo'].append({'tag': 'footer', 'label': self._label_text(el)})
            elif name in ('section', 'form'):
                # <section>/<form> are landmarks only when they have an accessible name (HTML-AAM).
                label = self._label_text(el) or _attr(el, 'title').strip()
                if label:
                    landmarks['region' if name == 'section' else 'form'].append({'tag': name, 'label': label})
        main_count = len(landmarks['main'])
        if main_count == 0:
            self._error('Landmarks', 'main', '<main> or role="main" not found',
                        'Add <main> tag for main content')
        elif main_count > 1:
            self._warn('Landmarks', 'main', f'Multiple main landmarks ({main_count} count)',
                       'There should be only one <main> on the page')
        nav_count = len(landmarks['navigation'])
        nav_labels = [n['label'].lower() for n in landmarks['navigation']]
        if nav_count > 1 and len(set(nav_labels)) < nav_count:
            # Several navs are fine when each has a unique label (ARIA landmark guidance).
            self._warn('Landmarks', 'nav', f'Multiple navigation landmarks ({nav_count} count)',
                       'Use aria-label to distinguish or reduce the count')
        has_all_critical = main_count > 0 and nav_count > 0
        if main_count > 0 and nav_count == 0:
            self._warn('Landmarks', 'nav', 'Navigation landmark not found',
                       'Add <nav> tag or role="navigation"')
        if len(landmarks['banner']) == 0:
            self._warn('Landmarks', 'header', 'Banner landmark (header) not found', 'Add <header> tag')
        if len(landmarks['contentinfo']) == 0:
            self._warn('Landmarks', 'footer', 'Contentinfo landmark (footer) not found', 'Add <footer> tag')
        return {
            'landmarks': landmarks,
            'has_main': main_count > 0,
            'has_navigation': nav_count > 0,
            'has_header': len(landmarks['banner']) > 0,
            'has_footer': len(landmarks['contentinfo']) > 0,
            'total_landmarks': sum(len(v) for v in landmarks.values()),
            'missing_critical': [] if has_all_critical else (
                (['main'] if main_count == 0 else []) +
                (['nav'] if nav_count == 0 else [])
            )
        }
    def _analyze_images(self) -> dict:
        images = self._images
        missing_alt = []
        empty_alt = []
        decorative = []
        informative = []
        hidden = 0
        for img in images:
            src = (_attr(img, 'src') or _attr(img, 'data-src')).strip()[:60]
            alt = img.get('alt')
            role = _role(img)
            if self._is_hidden(img):
                # aria-hidden / hidden images are not exposed to assistive tech: no alt needed.
                hidden += 1
                decorative.append({'src': src})
                continue
            if alt is None:
                if role in ('presentation', 'none'):
                    decorative.append({'src': src})
                    continue
                alt_name = self._labelledby_text(img) or _attr(img, 'aria-label').strip() or _attr(img, 'title').strip()
                if alt_name:
                    informative.append({'src': src, 'alt': alt_name[:50], 'element': img})
                    continue
                missing_alt.append({'src': src})
                self._error('Images', img, f'alt attribute missing: {src[:30]}...',
                            'Add alt attribute to all images')
            elif not _attr(img, 'alt').strip():
                empty_alt.append({'src': src})
                decorative.append({'src': src})
            else:
                informative.append({'src': src, 'alt': _attr(img, 'alt').strip()[:50], 'element': img})
        for img_data in informative:
            img_element = img_data['element']
            alt = img_data.get('alt', '')
            normalized = _normalize_phrase(alt)
            if normalized in GENERIC_ALT_TEXTS:
                self._warn('Images', img_element, 'Generic alt text used', 'Use descriptive alt text')
            elif _IMAGE_FILE_RE.match(alt.strip()):
                self._warn('Images', img_element, 'Alt text looks like a file name', 'Use descriptive alt text')
        return {
            'total': len(images),
            'missing_alt': len(missing_alt),
            'empty_alt': len(empty_alt),
            'decorative': len(decorative),
            'informative': len(informative),
            'hidden': hidden,
            'status': 'success' if len(missing_alt) == 0 else 'error',
            # Plain data only: results are JSON-serialised by /api/analyze.
            'samples': [{'src': d['src'], 'alt': d['alt']} for d in informative[:5]],
            'empty_alt_images': empty_alt
        }
    def _analyze_forms(self) -> dict:
        forms = self._forms
        inputs = self._inputs
        unlabeled = 0
        labeled = 0
        placeholder_only = 0
        for inp in inputs:
            if self._is_hidden(inp):
                continue
            inp_type = _attr(inp, 'type').strip().lower() if inp.name == 'input' else ''
            if inp_type == 'image':
                if self._accessible_name(inp):
                    labeled += 1
                else:
                    unlabeled += 1
                    self._error('Forms', inp, 'Image button without alt text',
                                'Add an alt attribute describing the action')
                continue
            if inp_type in NON_LABELABLE_INPUT_TYPES:
                continue
            if self._accessible_name(inp, use_placeholder=False):
                labeled += 1
            elif _attr(inp, 'placeholder').strip():
                # Placeholder does provide a (last-resort) accessible name, but it disappears
                # while typing: a warning, not a missing-label error (avoids double counting).
                labeled += 1
                placeholder_only += 1
                self._warn('Forms', inp, 'Placeholder used only as label', 'Add <label> or aria-label')
            else:
                unlabeled += 1
                field = _attr(inp, 'name') or inp_type or inp.name or 'unknown'
                self._error('Forms', inp, f'Form element without label ({field})',
                            'Match with <label for="...">')
        required = {id(el) for el in inputs if el.has_attr('required') or _is_true(el, 'aria-required')}
        return {
            'total_forms': len(forms),
            # Only fields that need a label; hidden/submit/button inputs are excluded so that
            # labeled + unlabeled == total_inputs.
            'total_inputs': labeled + unlabeled,
            'all_inputs': len(inputs),
            'labeled': labeled,
            'unlabeled': unlabeled,
            'placeholder_only': placeholder_only,
            'required_fields': len(required),
            'status': 'success' if unlabeled == 0 else 'error'
        }
    def _analyze_interactive_elements(self) -> dict:
        buttons = self._buttons
        empty_buttons = [b for b in buttons if not self._is_hidden(b) and not self._accessible_name(b)]
        empty_buttons += [
            inp for inp in self._by_tag.get('input', [])
            if _attr(inp, 'type').strip().lower() == 'button'
            and not self._is_hidden(inp) and not self._accessible_name(inp)
        ]
        for btn in empty_buttons:
            self._error('Interactive', btn, 'Empty button (no text or aria-label)',
                        'Add button content or aria-label')
        # Inaccessible clickable divs are reported once, by the keyboard check.
        clickable_divs = [d for d in self._by_tag.get('div', []) if _attr(d, 'onclick').strip()]
        positive_tabindex = [el for el in self._all_tags if (_tabindex(el) or 0) > 0]
        if positive_tabindex:
            self._warn('Interactive', positive_tabindex[0], f'{len(positive_tabindex)} positive tabindex uses',
                       'Prefer tabindex="0" or "-1"')
        return {
            'total': len(buttons) + len(clickable_divs),
            'buttons': len(buttons),
            'empty_buttons': len(empty_buttons),
            'clickable_divs': len(clickable_divs),
            'positive_tabindex': len(positive_tabindex),
            'elements': [
                {'tag': 'button', 'text': b.get_text(strip=True)[:30] or 'Empty', 'type': 'Button'} for b in buttons
            ] + [
                {'tag': 'div', 'text': d.get_text(strip=True)[:30], 'type': 'Clickable Div'} for d in clickable_divs
            ]
        }
    def _analyze_heading_structure(self) -> dict:
        headings = []
        prev_level = 0
        skip_issues = []
        empty_headings = 0
        for h in self._headings:
            if self._is_hidden(h):
                continue
            level = int(h.name[1])
            text = self._accessible_name(h)
            headings.append({'level': level, 'text': text[:50]})
            if not text:
                empty_headings += 1
                self._warn('Headings', h, f'Empty {h.name.upper()} heading',
                           'Give the heading text content or remove it')
            if prev_level > 0 and level > prev_level + 1:
                details = self._get_element_details(h)
                skip_issues.append({'from': prev_level, 'to': level, 'element': details['selector']})
                self.warnings.append({
                    'type': 'warning',
                    'category': 'Headings',
                    'element': details['selector'],
                    'snippet': details['snippet'],
                    'issue': f'Heading level skipped: H{prev_level} → H{level}',
                    'fix': 'Fix heading hierarchy (should be sequential)'
                })
            prev_level = level
        h1s = [h for h in headings if h['level'] == 1]
        if len(h1s) == 0:
            self._error('Headings', 'h1', 'H1 heading not found', 'Add a single H1 heading for the page')
        return {
            'total': len(headings),
            'structure': headings[:10],
            'skip_issues': skip_issues,
            'empty_headings': empty_headings,
            'has_h1': len(h1s) > 0
        }
    def _analyze_links(self) -> dict:
        links = self._links
        empty_links = []
        generic_links = []
        new_tab_links = []
        checked = 0
        for link in links:
            if self._is_hidden(link):
                continue
            checked += 1
            href = _attr(link, 'href').strip()
            # Every a[href] needs a name, including "#" and javascript: links (WCAG 2.4.4 / 4.1.2).
            effective_text = self._accessible_name(link)
            if not effective_text:
                empty_links.append({'href': href[:50], 'element': link})
            elif _normalize_phrase(effective_text) in GENERIC_LINK_TEXTS:
                generic_links.append({'text': effective_text, 'href': href[:30], 'element': link})
            if _attr(link, 'target').strip().lower() == '_blank':
                classes = link.get('class') or []
                hint_text = f"{effective_text} {_attr(link, 'title')}".lower()
                if 'external' not in classes and not any(h in hint_text for h in NEW_TAB_HINTS):
                    new_tab_links.append({'text': effective_text[:30] if effective_text else '[empty]', 'element': link})
        for link_data in empty_links:
            self._error('Links', link_data['element'], f'Empty link: {link_data["href"][:30]}',
                        'Add link text or aria-label')
        for link_data in generic_links:
            self._warn('Links', link_data['element'], f'Generic link text: "{link_data["text"]}"',
                       'Use descriptive link text')
        if new_tab_links:
            self._warn('Links', new_tab_links[0]['element'],
                       f'{len(new_tab_links)} links open in a new tab (without warning)',
                       'Add "Opens in new tab" indicator')
        return {
            'total': checked,
            'empty': len(empty_links),
            'generic': len(generic_links),
            'new_tab': len(new_tab_links),
            'status': 'success' if len(empty_links) == 0 else 'error'
        }
    def _analyze_focus_management(self) -> dict:
        main_ids = {_attr(m, 'id') for m in self._all_tags
                    if (m.name == 'main' or _role(m) == 'main') and _attr(m, 'id')}
        has_skip_link = False
        for link in self._links:
            href = _attr(link, 'href').strip()
            if not href.startswith('#') or len(href) < 2:
                continue
            if (href.lower() in SKIP_LINK_HREFS or href[1:] in main_ids
                    or _SKIP_LINK_RE.search(self._accessible_name(link))):
                has_skip_link = True
                break
        if not has_skip_link:
            self._warn('Focus', 'skip-link', 'Skip link not found', 'Add "Skip to main content" link')
        outline_removed = any(_OUTLINE_NONE_RE.search(style.get_text() or '')
                              for style in self._by_tag.get('style', []))
        inline_styles = [el for el in self._all_tags
                         if el.has_attr('style') and _OUTLINE_NONE_RE.search(_attr(el, 'style'))]
        if outline_removed or inline_styles:
            self._warn('Focus', inline_styles[0] if inline_styles and not outline_removed else 'style',
                       'Focus outline might be removed',
                       'Do not remove focus indicator or provide an alternative')
        return {
            'has_skip_link': has_skip_link,
            'outline_issues': outline_removed or len(inline_styles) > 0
        }
    @staticmethod
    def _font_size_px(style: str):
        m = _FONT_SIZE_RE.search(style)
        if not m:
            return None
        value, unit = float(m.group(1)), m.group(2).lower()
        if unit == 'px':
            return value
        if unit == 'pt':
            return value * 4 / 3
        return value * 16  # em/rem relative to the 16px default
    def _analyze_contrast_hints(self) -> dict:
        small_text_indicators = []
        color_indicators = []
        low_contrast = []
        for el in self._all_tags:
            if not el.has_attr('style'):
                continue
            style = _attr(el, 'style')
            size = self._font_size_px(style)
            if size is not None and 0 < size < 11:
                small_text_indicators.append(el)
            if el.name in ('span', 'div') and _COLOR_PROP_RE.search(style) and not el.get('aria-label'):
                color_indicators.append(el)
            # Real contrast check when both colours are declared inline on the same element.
            props = _style_props(el)
            fg = _parse_color(props.get('color', ''))
            bg = _parse_color(props.get('background-color', '') or props.get('background', ''))
            if fg is None or bg is None or self._is_hidden(el) or not el.get_text(strip=True):
                continue
            weight = props.get('font-weight', '')
            bold = weight in ('bold', 'bolder') or (weight.isdigit() and int(weight) >= 700)
            large = size is not None and (size >= 24 or (bold and size >= 18.66))
            required = 3.0 if large else 4.5
            ratio = _contrast_ratio(fg, bg)
            if ratio < required:
                low_contrast.append((el, ratio, required))
        if small_text_indicators:
            self._warn('Contrast', '*', f'{len(small_text_indicators)} potential very small text',
                       'Use minimum 12px font size')
        if low_contrast:
            el, ratio, required = low_contrast[0]
            self._warn('Contrast', el,
                       f'{len(low_contrast)} elements with insufficient color contrast (e.g. {ratio:.2f}:1, required {required}:1)',
                       'Increase contrast to at least 4.5:1 (3:1 for large text) - WCAG 1.4.3')
        return {
            'small_text_count': len(small_text_indicators),
            'color_only_count': len(color_indicators),
            'low_contrast_count': len(low_contrast),
            'status': 'success' if not small_text_indicators and not low_contrast else 'warning'
        }
    def _analyze_language(self) -> dict:
        html_tag = self.soup.find('html')
        lang = _attr(html_tag, 'lang').strip() if html_tag else ''
        xml_lang = _attr(html_tag, 'xml:lang').strip() if html_tag else ''
        primary = lang or xml_lang
        if not primary:
            self._error('Dil', 'html', 'Page language is not defined',
                        'Specify language like <html lang="en">')
        elif not _LANG_RE.match(primary):
            self._warn('Dil', 'html', f'Page language code is invalid: "{primary[:20]}"',
                       'Use a valid BCP 47 code like <html lang="en">')
        lang_changes = [el for el in self._all_tags if el.name != 'html' and el.has_attr('lang')]
        hreflang_tags = [el for el in self._by_tag.get('link', []) if el.has_attr('hreflang')]
        hreflang_meta = [el for el in self._by_tag.get('a', []) if el.has_attr('hreflang')]
        total_hreflang = len(hreflang_tags) + len(hreflang_meta)
        alternate_languages = set()
        for tag in hreflang_tags:
            hreflang_val = _attr(tag, 'hreflang').strip()
            if hreflang_val and hreflang_val.lower() != 'x-default':
                alternate_languages.add(hreflang_val)
        is_multilingual = total_hreflang > 0 or len(lang_changes) > 0
        return {
            'primary_language': primary,
            'has_language': bool(primary),
            'language_changes': len(lang_changes),
            'hreflang_count': total_hreflang,
            'alternate_languages': sorted(alternate_languages)[:5],
            'is_multilingual': is_multilingual,
            'status': 'success' if primary else 'error'
        }
    def _analyze_tables(self) -> dict:
        tables = self._tables
        data_tables = []
        layout_tables = []
        has_problem = False
        # Attribute each cell/row to its own (nearest) table so nested tables are not mixed up.
        owned = defaultdict(lambda: {'th': [], 'scope': 0, 'td_headers': 0, 'rows': []})
        for el in self._all_tags:
            if el.name not in ('th', 'td', 'tr') and _role(el) not in ('columnheader', 'rowheader'):
                continue
            owner = el.find_parent('table')
            if owner is None:
                continue
            info = owned[id(owner)]
            if el.name == 'tr':
                info['rows'].append(el)
                continue
            if el.name == 'th' or _role(el) in ('columnheader', 'rowheader'):
                info['th'].append(el)
            if el.has_attr('scope'):
                info['scope'] += 1
            if el.name == 'td' and el.has_attr('headers'):
                info['td_headers'] += 1
        for table in tables:
            info = owned[id(table)]
            headers = info['th']
            if _role(table) in ('presentation', 'none'):
                layout_tables.append(table)
                continue
            rows = info['rows']
            if not headers:
                # Layout-table heuristics (as used by axe/HTML-AAM): nested tables or a
                # single row/column without any header cells are not data tables.
                first_cells = rows[0].find_all(['td', 'th'], recursive=False) if rows else []
                if (len(rows) <= 1 or len(first_cells) <= 1
                        or table.find('table') is not None):
                    layout_tables.append(table)
                    continue
            caption = table.find('caption', recursive=False)
            summary = _attr(table, 'summary').strip()
            table_label = self._label_text(table)
            scope_count = info['scope']
            table_info = {
                'has_headers': len(headers) > 0,
                'has_caption': caption is not None,
                'has_summary': bool(summary),
                'header_count': len(headers),
                'scope_count': scope_count
            }
            data_tables.append(table_info)
            if len(headers) == 0:
                has_problem = True
                self._error('Tablolar', table, 'Table heading (<th>) not found',
                            'Add <th> tags for table columns')
            else:
                header_rows = {id(th.parent) for th in headers}
                # scope/headers only matter when headers run in both directions (row + column).
                if len(header_rows) > 1 and scope_count == 0 and info['td_headers'] == 0:
                    has_problem = True
                    self._warn('Tablolar', table, 'Scope attribute missing in table headings',
                               'Add <th scope="col"> or <th scope="row">')
            if not caption and not summary and not table_label:
                has_problem = True
                self._warn('Tablolar', table, 'Table caption missing', 'Explain table purpose with <caption>')
        return {
            'total': len(tables),
            'data_tables': len(data_tables),
            'layout_tables': len(layout_tables),
            'tables': data_tables[:5],
            'status': 'warning' if has_problem else 'success'
        }
    def _analyze_media_accessibility(self) -> dict:
        videos = self._videos
        audios = self._audios
        iframes = self._iframes
        videos_with_captions = 0
        videos_with_controls = 0
        videos_needing_captions = 0
        for video in videos:
            tracks = video.find_all('track')
            captions = [t for t in tracks if _attr(t, 'kind').strip().lower() in ('captions', 'subtitles')]
            if video.has_attr('controls'):
                videos_with_controls += 1
            if captions:
                videos_with_captions += 1
                videos_needing_captions += 1
            elif video.has_attr('muted') or self._is_hidden(video):
                # A muted (e.g. background) video has no audio to caption (WCAG 1.2.2).
                continue
            else:
                videos_needing_captions += 1
                self._warn('Medya', video, 'Video captions not found', 'Add subtitles with <track kind="captions">')
        video_platforms = ('youtube', 'vimeo', 'dailymotion', 'wistia', 'twitch')
        video_embeds = [i for i in iframes if any(p in _attr(i, 'src').lower() for p in video_platforms)]
        video_embed_ids = {id(i) for i in video_embeds}
        for frame in iframes:
            # Every visible iframe needs an accessible name (WCAG 4.1.2, axe frame-title).
            if self._is_hidden(frame) or self._accessible_name(frame) or self._label_text(frame):
                continue
            if id(frame) in video_embed_ids:
                self._warn('Medya', frame, 'Video iframe has no title', 'Add title attribute to iframe element')
            else:
                self._warn('Medya', frame, 'Iframe has no title', 'Add title attribute to iframe element')
        for audio in audios:
            # "controls" is a boolean attribute: present as controls="" (falsy), so use has_attr.
            if not audio.has_attr('controls') and not self._is_hidden(audio):
                self._warn('Medya', audio, 'Audio controls missing', 'Add controls attribute')
        return {
            'videos': len(videos),
            'audios': len(audios),
            'video_embeds': len(video_embeds),
            'videos_with_captions': videos_with_captions,
            'videos_with_controls': videos_with_controls,
            'status': 'success' if videos_with_captions >= videos_needing_captions else 'warning'
        }
    def _analyze_keyboard_accessibility(self) -> dict:
        negative_tabindex = [el for el in self._all_tags if (_tabindex(el) or 0) < -1]
        click_handlers = ['onclick', 'onmousedown', 'onmouseup', 'ondblclick']
        unique_click_elements = [el for el in self._all_tags
                                 if el.attrs and any(_attr(el, h).strip() for h in click_handlers)]
        keyboard_roles = ['button', 'link', 'menuitem', 'tab', 'checkbox', 'radio', 'switch',
                          'option', 'treeitem', 'menuitemcheckbox', 'menuitemradio', 'gridcell']
        native = ['a', 'button', 'input', 'select', 'textarea', 'summary', 'label', 'option',
                  'details', 'area', 'audio', 'video', 'iframe', 'html', 'body']
        inaccessible_clicks = []
        for el in unique_click_elements:
            tag_name = el.name.lower()
            # html/body handlers are event delegation, not a control.
            if tag_name in native:
                continue
            if el.find_parent(['a', 'button', 'label', 'summary']):
                continue
            if self._is_hidden(el):
                continue
            # A widget role without tabindex is reported by the ARIA checks; tabindex >= 0
            # makes the element keyboard reachable.
            if _role(el) in keyboard_roles or self._is_tabbable(el):
                continue
            handler = next(h for h in click_handlers if _attr(el, h).strip())
            inaccessible_clicks.append({
                'tag': tag_name,
                'text': el.get_text(strip=True)[:30] or '[empty]',
                'handler': handler,
                'element': el
            })
        for item in inaccessible_clicks:
            details = self._get_element_details(item.pop('element'))
            self.issues.append({
                'type': 'error',
                'category': 'Klavye',
                'element': f'{item["tag"]}[{item["handler"]}]',
                'snippet': details['snippet'],
                'issue': f'Klavye ile erişilemeyen element: "{item["text"]}"',
                'fix': 'tabindex="0" ve role="button" ekleyin veya <button> kullanın'
            })
        mouse_only_handlers = ['onmouseover', 'onmouseout', 'onmouseenter', 'onmouseleave']
        keyboard_handlers = ['onfocus', 'onblur', 'onfocusin', 'onfocusout', 'onkeydown', 'onkeyup']
        mouse_only_elements = []
        for el in self._all_tags:
            if not el.attrs:
                continue
            handlers = [h for h in mouse_only_handlers if el.has_attr(h)]
            if handlers and not any(_attr(el, h).strip() for h in keyboard_handlers):
                mouse_only_elements.append({'tag': el.name, 'handler': handlers[0], 'element': el})
        for item in mouse_only_elements:
            details = self._get_element_details(item.pop('element'))
            self.warnings.append({
                'type': 'warning',
                'category': 'Klavye',
                'element': f'{item["tag"]}[{item["handler"]}]',
                'snippet': details['snippet'],
                'issue': 'Mouse-only etkileşim, klavye alternatifi yok',
                'fix': 'onfocus/onblur veya onkeydown ekleyin'
            })
        # accesskey is a multi-valued attribute (BeautifulSoup returns a list).
        accesskey_values = Counter()
        for el in self._all_tags:
            if el.has_attr('accesskey'):
                for key in _attr(el, 'accesskey').lower().split():
                    accesskey_values[key] += 1
        duplicates = sorted(k for k, c in accesskey_values.items() if c > 1)
        if duplicates:
            self._warn('Klavye', '*[accesskey]', f'Çakışan accesskey değerleri: {", ".join(duplicates)}',
                       'Her accesskey benzersiz olmalı')
        modals = [el for el in self._all_tags if _role(el) in ('dialog', 'alertdialog')]
        for modal in modals:
            if not _attr(modal, 'aria-modal').strip():
                self._warn('Klavye', modal, 'Modal dialog aria-modal özelliği eksik', 'aria-modal="true" ekleyin')
        total_click_handlers = len(unique_click_elements)
        inaccessible_count = len(inaccessible_clicks)
        if inaccessible_count > 0:
            status = 'error'
            status_message = f'{inaccessible_count} element klavye ile erişilemiyor'
        elif len(mouse_only_elements) > 0:
            status = 'warning'
            status_message = f'{len(mouse_only_elements)} mouse-only element'
        elif total_click_handlers == 0:
            status = 'info'
            status_message = 'Inline click handler bulunamadı'
        else:
            status = 'success'
            status_message = 'Tüm elementler erişilebilir'
        return {
            'total_click_handlers': total_click_handlers,
            'onclick_inaccessible': inaccessible_count,
            'inaccessible_elements': inaccessible_clicks[:5],
            'mouse_only_events': len(mouse_only_elements),
            'negative_tabindex': len(negative_tabindex),
            'accesskey_duplicates': len(duplicates),
            'modals_checked': len(modals),
            'status': status,
            'status_message': status_message
        }
    def _analyze_live_regions(self) -> dict:
        live_regions = [el for el in self._all_tags if el.has_attr('aria-live')]
        alerts = [el for el in self._all_tags if _role(el) == 'alert']
        status = [el for el in self._all_tags if _role(el) == 'status']
        log = [el for el in self._all_tags if _role(el) == 'log']
        for region in live_regions:
            live_value = _attr(region, 'aria-live').strip().lower()
            if live_value not in ['polite', 'assertive', 'off']:
                self._warn('Live Regions', region.name, f'Geçersiz aria-live değeri: {live_value}',
                           'polite, assertive veya off kullanın')
        has_live_regions = len(live_regions) + len(alerts) + len(status) + len(log) > 0
        return {
            'total': len(live_regions) + len(alerts) + len(status) + len(log),
            'aria_live': len(live_regions),
            'alerts': len(alerts),
            'status': len(status),
            'log': len(log),
            'has_live_regions': has_live_regions
        }
    def _analyze_page_structure(self) -> dict:
        # The document title, not an inline <svg><title> (image label).
        titles = [t for t in self.soup.find_all('title') if not t.find_parent(['svg', 'math'])]
        title_text = _collapse(titles[0].get_text()) if titles else ''
        if not title_text:
            self._error('Sayfa Yapısı', 'title', 'Sayfa başlığı (<title>) bulunamadı',
                        'Anlamlı bir <title> etiketi ekleyin')
        elif len(title_text) < 10:
            self._warn('Sayfa Yapısı', 'title', 'Sayfa başlığı çok kısa', 'Daha açıklayıcı bir başlık kullanın')
        viewport = next((m for m in self._by_tag.get('meta', [])
                         if _attr(m, 'name').strip().lower() == 'viewport'), None)
        viewport_content = _attr(viewport, 'content') if viewport else ''
        props = {}
        for part in re.split(r'[,;]', viewport_content):
            if '=' in part:
                key, _, value = part.partition('=')
                props[key.strip().lower()] = value.strip().strip('"\'').lower()
        zoom_disabled = props.get('user-scalable') in ('no', '0')
        try:
            max_scale = float(props['maximum-scale']) if 'maximum-scale' in props else None
        except ValueError:
            max_scale = None
        if viewport and zoom_disabled:
            self._error('Sayfa Yapısı', 'meta[viewport]', 'Kullanıcı yakınlaştırması engellenmiş',
                        'user-scalable=no kaldırın, minimum-scale/maximum-scale kullanmayın')
        elif viewport and max_scale is not None and max_scale < 2:
            # WCAG 1.4.4: content must be zoomable to 200% (axe meta-viewport).
            self._warn('Sayfa Yapısı', 'meta[viewport]', 'Yakınlaştırma sınırlandırılmış',
                       'maximum-scale kısıtlamasını kaldırın')
        return {
            'has_title': bool(title_text),
            'title_length': len(title_text),
            'title_text': title_text[:60],
            'has_viewport': viewport is not None,
            'zoom_disabled': zoom_disabled if viewport else False
        }
    def _analyze_semantic_html(self) -> dict:
        semantic_tag_names = ['header', 'main', 'nav', 'footer', 'article', 'section',
                              'aside', 'figure', 'figcaption', 'time', 'mark', 'details']
        semantic_elements = {tag: len(self._by_tag.get(tag, [])) for tag in semantic_tag_names}
        total_semantic = sum(semantic_elements.values())
        all_divs = len(self._by_tag.get('div', []))
        all_spans = len(self._by_tag.get('span', []))
        div_ratio = all_divs / (total_semantic + 1) if total_semantic > 0 else float('inf')
        if total_semantic == 0:
            self._warn('Semantik', '*', 'Semantik HTML elementleri kullanılmamış',
                       'header, main, nav, footer gibi semantik etiketler kullanın')
        elif div_ratio > 10:
            self._warn('Semantik', 'div', f'Çok fazla div kullanımı ({all_divs} div)',
                       'Uygun yerlerde semantik elementler tercih edin')
        b_tags = len(self._by_tag.get('b', []))
        strong_tags = len(self._by_tag.get('strong', []))
        if b_tags > strong_tags:
            self._warn('Semantik', 'b', f'<b> yerine <strong> tercih edilmeli ({b_tags} b, {strong_tags} strong)',
                       'Önem için <strong>, stil için CSS kullanın')
        return {
            'elements': semantic_elements,
            'total_semantic': total_semantic,
            'div_count': all_divs,
            'span_count': all_spans,
            'div_ratio': round(div_ratio, 2) if div_ratio != float('inf') else 'N/A',
            'status': 'success' if total_semantic > 0 else 'warning'
        }
    def _analyze_touch_targets(self) -> dict:
        clickable_names = {'a', 'button', 'input', 'select', 'textarea'}
        clickable_elements = [el for el in self._all_tags if el.name in clickable_names]
        small_targets = []
        inline_styles_checked = 0
        for el in clickable_elements:
            if not el.has_attr('style') or self._is_hidden(el):
                continue
            inline_styles_checked += 1
            sizes = [float(v) for _, v in _DIMENSION_RE.findall(_attr(el, 'style'))]
            # <=1px is the visually-hidden (sr-only) pattern, not a real target.
            if any(1 < s < 24 for s in sizes) and not any(s <= 1 for s in sizes):
                small_targets.append(el)
        if small_targets:
            self._warn('Touch Targets', small_targets[0],
                       f'{len(small_targets)} küçük dokunma hedefi (24x24px altı)',
                       'Tıklanabilir alanları en az 24x24 CSS piksel yapın (WCAG 2.5.8)')
        short_links = []
        for link in self._by_tag.get('a', []):
            if self._is_hidden(link):
                continue
            text = link.get_text(strip=True)
            if text and len(text) <= 2 and not _attr(link, 'aria-label').strip():
                short_links.append({'text': text, 'href': _attr(link, 'href')[:30]})
        if len(short_links) > 2:
            self._warn('Touch Targets', 'a', f'{len(short_links)} çok kısa link metni',
                       'Daha uzun link metni veya daha büyük tıklama alanı sağlayın')
        return {
            'total_clickable': len(clickable_elements),
            'small_targets': len(small_targets),
            'short_links': len(short_links),
            'short_link_samples': short_links[:5],
            'status': 'success' if len(short_links) <= 2 and not small_targets else 'warning'
        }
    @staticmethod
    def _is_icon_font(tag) -> bool:
        if tag.name not in ('i', 'span'):
            return False
        for cls in tag.get('class') or []:
            if cls.startswith(('fa-', 'icon-', 'glyphicon', 'bi-')) or cls in (
                    'fa', 'fas', 'far', 'fab', 'fal', 'material-icons', 'material-symbols-outlined'):
                return True
        return False
    def _analyze_text_alternatives(self) -> dict:
        svgs = self._svgs
        svg_issues = []
        for svg in svgs:
            if svg.find_parent('svg') or self._is_hidden(svg):
                continue  # nested svg / aria-hidden decorative icon
            role = _role(svg)
            if role in ('presentation', 'none'):
                continue
            if self._accessible_name(svg) or self._label_text(svg):
                continue
            if role in ('img', 'graphics-document', 'graphics-symbol'):
                svg_issues.append(svg)  # declared as an image but has no name (axe svg-img-alt)
            elif not svg.find_parent(['a', 'button', 'label', 'summary']):
                # Inside a control the control's name is what matters (checked by link/button rules).
                svg_issues.append(svg)
        if svg_issues:
            self._warn('Metin Alternatifleri', svg_issues[0], f'{len(svg_issues)} SVG erişilebilir isim yok',
                       '<title> veya aria-label ekleyin')
        icon_elements = [el for el in self._all_tags if self._is_icon_font(el)]
        icons_without_label = []
        for icon in icon_elements:
            if self._is_hidden(icon):
                continue  # aria-hidden icon: the parent control's name is checked elsewhere
            if _attr(icon, 'aria-label').strip() or _attr(icon, 'title').strip() or self._labelledby_text(icon):
                continue
            parent = icon.parent
            if isinstance(parent, Tag):
                parent_text = self._subtree_text(parent)
                parent_label = self._label_text(parent) or _attr(parent, 'title').strip()
                if not parent_text and not parent_label:
                    icons_without_label.append(icon)
        if len(icons_without_label) > 3:
            self._warn('Metin Alternatifleri', 'i.icon', f'{len(icons_without_label)} ikon etiketsiz',
                       'aria-hidden="true" veya sr-only metin ekleyin')
        return {
            'svgs': len(svgs),
            'svg_issues': len(svg_issues),
            'icon_fonts': len(icon_elements),
            'icons_without_label': len(icons_without_label),
            'status': 'success' if len(svg_issues) == 0 else 'warning'
        }
    def _analyze_timing_controls(self) -> dict:
        meta_refresh = next((m for m in self._by_tag.get('meta', [])
                             if _attr(m, 'http-equiv').strip().lower() == 'refresh'), None)
        refresh_issue = False
        if meta_refresh is not None:
            content = _attr(meta_refresh, 'content').strip()
            match = re.match(r'^\s*(\d+(?:\.\d+)?)', content)
            delay = float(match.group(1)) if match else 0.0
            has_url = 'url' in content.lower()
            # An instant redirect (delay 0) is allowed (WCAG H76); timed redirects and
            # periodic reloads are failures F40/F41.
            if delay > 0 or not has_url:
                refresh_issue = True
                self._error('Zamanlama', 'meta[refresh]', f'Meta refresh kullanılıyor: {content[:30]}',
                            'Otomatik yenileme yerine kullanıcı kontrolü sağlayın')
        autoplay_videos = [v for v in self._videos if v.has_attr('autoplay')]
        autoplay_audios = [a for a in self._audios if a.has_attr('autoplay')]
        unmuted_autoplay = 0
        for video in autoplay_videos:
            # "muted" is a boolean attribute (muted="" is falsy): check presence.
            if not video.has_attr('muted'):
                unmuted_autoplay += 1
                self._error('Zamanlama', video, 'Sesli video otomatik oynatılıyor',
                            'muted özelliği ekleyin veya autoplay kaldırın')
        if autoplay_audios:
            self._error('Zamanlama', 'audio[autoplay]', 'Audio otomatik oynatılıyor',
                        'Autoplay kaldırın, kullanıcının başlatmasına izin verin')
        marquees = self._by_tag.get('marquee', [])
        blinks = self._by_tag.get('blink', [])
        if marquees:
            self._error('Zamanlama', 'marquee', f'{len(marquees)} hareketli yazı (marquee)',
                        'Marquee kullanmayın, CSS animasyonlarını durdurmayı sağlayın')
        return {
            'has_meta_refresh': meta_refresh is not None,
            'autoplay_videos': len(autoplay_videos),
            'autoplay_audios': len(autoplay_audios),
            'marquees': len(marquees),
            'blinks': len(blinks),
            'status': 'error' if (refresh_issue or autoplay_audios or marquees or unmuted_autoplay) else 'success'
        }
    def _calculate_weighted_score(self, images, forms, interactive, aria, headings, links, language, keyboard):
        breakdown = {}
        total_weighted_score = 0
        active_weight = 0.0
        img_total = images.get('total', 0)
        img_score = 100
        img_details = []
        if img_total > 0:
            missing_alt = images.get('missing_alt', 0)
            empty_alt = images.get('empty_alt', 0)
            img_details.append({'label': 'Toplam Görsel', 'value': f"{img_total} adet", 'status': 'neutral'})
            if missing_alt > 0:
                deduction = min(100, (missing_alt / img_total) * 150)
                img_score -= deduction
                img_details.append({
                    'label': 'Eksik Alt Etiketi',
                    'value': f"{missing_alt} adet",
                    'impact': f"-{int(deduction)} Puan",
                    'status': 'error'
                })
            else:
                img_details.append({'label': 'Alt Etiketleri', 'value': 'Tamam', 'impact': '+20 Puan', 'status': 'success'})
            if empty_alt > 0:
                img_details.append({'label': 'Boş Alt (Dekoratif)', 'value': f"{empty_alt} adet", 'status': 'warning'})
            img_score = max(0, int(img_score))
            active_weight += 0.20
            total_weighted_score += img_score * 0.20
            breakdown['images'] = {
                'score': img_score,
                'weight': 20,
                'details': img_details
            }
        else:
            breakdown['images'] = None
        form_total = forms.get('total_inputs', 0)
        form_score = 100
        form_details = []
        if form_total > 0:
            unlabeled = forms.get('unlabeled', 0)
            form_details.append({'label': 'Form Elemanları', 'value': f"{form_total} adet", 'status': 'neutral'})
            if unlabeled > 0:
                deduction = min(100, (unlabeled / form_total) * 120)
                form_score -= deduction
                form_details.append({
                    'label': 'Etiketsiz Alanlar',
                    'value': f"{unlabeled} adet",
                    'impact': f"-{int(deduction)} Puan",
                    'status': 'error'
                })
            else:
                form_details.append({'label': 'Etiketleme', 'value': 'Kusursuz', 'impact': '+20 Puan', 'status': 'success'})
            form_score = max(0, int(form_score))
            active_weight += 0.20
            total_weighted_score += form_score * 0.20
            breakdown['forms'] = {
                'score': form_score,
                'weight': 20,
                'details': form_details
            }
        else:
            breakdown['forms'] = None
        int_score = 100
        int_details = []
        if keyboard.get('status') == 'error':
            int_score -= 40
            int_details.append({'label': 'Klavye Erişimi', 'value': 'Hatalı', 'impact': '-40 Puan', 'status': 'error'})
        else:
            int_details.append({'label': 'Klavye Erişimi', 'value': 'Uygun', 'impact': '+15 Puan', 'status': 'success'})
        onclick_bad = keyboard.get('onclick_inaccessible', 0)
        if onclick_bad > 0:
            int_score -= 20
            int_details.append({'label': 'Erişilmez Tıklamalar', 'value': f"{onclick_bad} adet", 'impact': '-20 Puan', 'status': 'warning'})
        empty_btns = interactive.get('empty_buttons', 0)
        if empty_btns > 0:
            deduction = min(30, empty_btns * 10)
            int_score -= deduction
            int_details.append({'label': 'Boş Butonlar', 'value': f"{empty_btns} adet", 'impact': f"-{deduction} Puan", 'status': 'error'})
        int_score = max(0, int(int_score))
        active_weight += 0.25
        total_weighted_score += int_score * 0.25
        breakdown['interactive'] = {
            'score': int_score,
            'weight': 25,
            'details': int_details
        }
        struct_score = 100
        struct_details = []
        headings_total = headings.get('total', 0)
        if headings_total == 0:
            struct_details.append({'label': 'Başlık Yapısı', 'value': 'Yok', 'impact': 'Bilgi', 'status': 'neutral'})
        else:
            if not headings.get('has_h1'):
                struct_score -= 25
                struct_details.append({'label': 'H1 Başlığı', 'value': 'Eksik', 'impact': '-25 Puan', 'status': 'error'})
            else:
                struct_details.append({'label': 'H1 Başlığı', 'value': 'Mevcut', 'impact': '+10 Puan', 'status': 'success'})
            skip_issues = len(headings.get('skip_issues', []))
            if skip_issues > 0:
                deduction = min(20, skip_issues * 5)
                struct_score -= deduction
                struct_details.append({'label': 'Hiyerarşi Hatası', 'value': f"{skip_issues} adet", 'impact': f"-{deduction} Puan", 'status': 'warning'})
        link_empty = links.get('empty', 0)
        if link_empty > 0:
            deduction = min(25, link_empty * 5)
            struct_score -= deduction
            struct_details.append({'label': 'Boş Linkler', 'value': f"{link_empty} adet", 'impact': f"-{deduction} Puan", 'status': 'error'})
        struct_score = max(0, int(struct_score))
        active_weight += 0.20
        total_weighted_score += struct_score * 0.20
        breakdown['structure'] = {
            'score': struct_score,
            'weight': 20,
            'details': struct_details
        }
        aria_score = 100
        aria_details = []
        if not language.get('has_language'):
            aria_score -= 40
            aria_details.append({'label': 'Dil Tanımı (<html lang>)', 'value': 'Eksik', 'impact': '-40 Puan', 'status': 'error'})
        else:
            aria_details.append({'label': 'Dil Tanımı', 'value': language.get('primary_language'), 'impact': '+20 Puan', 'status': 'success'})
        aria_issues_count = len([i for i in self.issues if i.get('category') == 'ARIA'])
        if aria_issues_count > 0:
            deduction = min(60, aria_issues_count * 10)
            aria_score -= deduction
            aria_details.append({'label': 'ARIA Hataları', 'value': f"{aria_issues_count} adet", 'impact': f"-{deduction} Puan", 'status': 'error'})
        aria_score = max(0, int(aria_score))
        active_weight += 0.15
        total_weighted_score += aria_score * 0.15
        breakdown['aria'] = {
            'score': aria_score,
            'weight': 15,
            'details': aria_details
        }
        if active_weight > 0:
            final_score = total_weighted_score / active_weight
        else:
            final_score = 0
        return {
            'total_score': int(final_score),
            'breakdown': breakdown
        }
