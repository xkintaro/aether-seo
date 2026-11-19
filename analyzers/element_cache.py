from bs4 import BeautifulSoup

_HEADINGS = frozenset({'h1', 'h2', 'h3', 'h4', 'h5', 'h6'})
_FORM_CONTROLS = frozenset({'input', 'select', 'textarea'})
_SIMPLE = {
    'img': 'images',
    'video': 'videos',
    'audio': 'audios',
    'iframe': 'iframes',
    'svg': 'svgs',
    'button': 'buttons',
    'form': 'forms',
    'table': 'tables',
    'script': 'scripts',
    'style': 'styles',
    'link': 'link_tags',
    'embed': 'embed_tags',
    'object': 'object_tags',
}


class ElementCache:
    """Element lists shared (read-only) by all analyzers of one analysis run.

    Built in a single pass over the tree instead of one find_all() per tag type;
    every list keeps document order, exactly like find_all().
    """

    def __init__(self, soup: BeautifulSoup):
        for attr in _SIMPLE.values():
            setattr(self, attr, [])
        self.links = []
        self.headings = []
        self.inputs = []
        self.all_with_style = []
        simple = {tag: getattr(self, attr) for tag, attr in _SIMPLE.items()}
        for tag in soup.find_all(True):
            name = tag.name
            bucket = simple.get(name)
            if bucket is not None:
                bucket.append(tag)
            elif name == 'a':
                if tag.get('href') is not None:
                    self.links.append(tag)
            elif name in _HEADINGS:
                self.headings.append(tag)
            elif name in _FORM_CONTROLS:
                self.inputs.append(tag)
            if tag.get('style') is not None:
                self.all_with_style.append(tag)

    def as_dict(self) -> dict:
        return {
            'images': self.images,
            'links': self.links,
            'headings': self.headings,
            'videos': self.videos,
            'audios': self.audios,
            'iframes': self.iframes,
            'svgs': self.svgs,
            'buttons': self.buttons,
            'inputs': self.inputs,
            'forms': self.forms,
            'tables': self.tables,
        }
