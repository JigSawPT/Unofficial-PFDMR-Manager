"""The language of the windows made with Tk; Language.cs does the same for the others, with the same file of texts.

Inside the program every text stays in English, because some code goes by it (which choice of a list is on, whether a message is
still the one shown). It is translated on its way to the screen and turned back when the program reads it. With English, which is
what applies when nothing was chosen, nothing here is installed."""
import json
import os
import re
from pathlib import Path

CODES = ('en', 'de')
HERE = Path(__file__).resolve().parents[1]
_HOLE = re.compile(r'\{(\d+)\}')
_ENDS = re.compile(r'(?<=[.!?…])(?= )')
_COLONS = re.compile(r'(?<=:)(?= )')
_COLUMNS = re.compile(r'( {2,})')
BETWEEN = (' · ', ' | ', '; ')


def chosen(root=HERE, env=None):
    """The Manager's windows say it to the programs they start; from the command line, the choice saved in the Manager."""
    env = os.environ if env is None else env
    if env.get('PFDM_LANGUAGE') in CODES:
        return env['PFDM_LANGUAGE']
    try:
        code = json.loads((Path(root) / 'state/language.json').read_text(encoding='utf-8-sig')).get('language')
    except (OSError, ValueError, AttributeError):
        return 'en'
    return code if code in CODES else 'en'


class Texts:
    def __init__(self, data):
        self.whole = data['texts']
        self.templates = []
        for text, shown in data['templates'].items():
            pieces = re.split(r'\{\d+\}', text)
            self.templates.append((sum(map(len, pieces)), max(pieces, key=len),
                                   re.compile('^' + '(.+?)'.join(map(re.escape, pieces)) + r'\Z', re.S), shown))
        self.templates.sort(key=lambda row: -row[0])
        self.cache, self.back = {}, {}
        self.missing = os.environ.get('PFDM_LANGUAGE_MISSING')

    def show(self, text):
        """The text as the person reads it. A text with no translation is shown as it is."""
        if not isinstance(text, str) or not text:
            return text
        if text not in self.cache:
            if len(self.cache) > 5000:
                self.cache.clear()
            shown = self._find(text, 0)
            if shown is None and self.missing:
                try:
                    with open(self.missing, 'a', encoding='utf-8') as file:
                        file.write(json.dumps(text, ensure_ascii=False) + '\n')
                except OSError:
                    pass
            self.cache[text] = text if shown is None else shown
        shown = self.cache[text]
        if shown != text:
            if len(self.back) > 5000:
                self.back.clear()
            self.back[shown] = text
        return shown

    def own(self, shown):
        """The program's own text for one that is on the screen."""
        return self.back.get(shown, shown) if isinstance(shown, str) else shown

    def _find(self, text, depth):
        if text in self.whole:
            return self.whole[text]
        bare = text.strip()
        if not bare:
            return None
        if bare != text:
            shown = self._find(bare, depth)
            return None if shown is None else text[:text.index(bare)] + shown + text[len(text.rstrip()):]
        if text[-1] in '.:' and text[:-1] in self.whole:
            return self.whole[text[:-1]] + text[-1]
        if depth > 6:
            return None
        if '\n' not in text or len(text) < 400:
            for _, longest, match, shown in self.templates:
                if longest in text:
                    found = match.match(text)
                    # "{0} min ago" is about one part of "Headset 67% · 1 min ago", not about all of it.
                    if found and not any(' · ' in value for value in found.groups()):
                        value = lambda hole: self._find(found[int(hole[1]) + 1], depth + 1) or found[int(hole[1]) + 1]
                        return _HOLE.sub(value, shown)
        if '\n' in text:
            return self._pieces(text.split('\n'), '\n', depth)
        if text.startswith('• '):
            shown = self._find(text[2:], depth + 1)
            return None if shown is None else '• ' + shown
        pieces = _ENDS.split(text)
        if len(pieces) > 1:
            return self._pieces(pieces, '', depth)
        for separator in BETWEEN:
            if separator in text:
                return self._pieces(text.split(separator), separator, depth)
        if '  ' in text:
            return self._columns(_COLUMNS.split(text), depth)
        pieces = _COLONS.split(text)
        return self._pieces(pieces, '', depth) if len(pieces) > 1 else None

    def _pieces(self, pieces, separator, depth):
        shown = [self._find(piece, depth + 1) if piece else None for piece in pieces]
        if not any(value is not None for value in shown):
            return None
        return separator.join(piece if value is None else value for piece, value in zip(pieces, shown))

    def _columns(self, cells, depth):
        """A table written with spaces: every column starts where it did, when its text still fits."""
        line, wanted, any_shown = '', 0, False
        for index in range(0, len(cells), 2):
            shown = self._find(cells[index], depth + 1) if cells[index] else None
            any_shown = any_shown or shown is not None
            line += cells[index] if shown is None else shown
            if index + 1 < len(cells):
                wanted += len(cells[index]) + len(cells[index + 1])
                line = line.ljust(max(wanted, len(line) + 2))
        return line if any_shown else None


texts = None


def load(code):
    global texts
    texts = Texts(json.loads((HERE / 'languages' / (code + '.json')).read_text(encoding='utf-8')))
    return texts


def show(text):
    return texts.show(text) if texts is not None else text


def install(root=HERE):
    """Before the first window: from here on Tk's widgets show the chosen language. True when it is not English."""
    code = chosen(root)
    if code == 'en':
        return False
    if texts is not None:
        return True
    try:
        load(code)
    except (OSError, ValueError, KeyError):
        return False        # its texts cannot be read: the windows stay in English
    import tkinter
    from tkinter import font
    options, cget = tkinter.Misc._options, tkinter.Misc.cget
    set_value, get_value, measure = tkinter.Variable.set, tkinter.StringVar.get, font.Font.measure

    def shown_options(self, cnf, kw=None):
        both = tkinter._cnfmerge((cnf, kw)) if kw else tkinter._cnfmerge(cnf)
        changed = {}
        for name in ('text', 'label'):
            if isinstance(both.get(name), str):
                changed[name] = show(both[name])
        if isinstance(both.get('values'), (list, tuple)):
            changed['values'] = [show(value) for value in both['values']]
        return options(self, {**both, **changed} if changed else both)

    def own_option(self, key):
        value = cget(self, key)
        return texts.own(value) if key == 'text' else value

    def shown_value(self, value):
        """What the program puts in a variable. What the person types never comes this way, so it is never turned back."""
        shown = show(value)
        if shown != value:
            self.__dict__.setdefault('_pfdm_own', {})[shown] = value
        return set_value(self, shown)

    def own_value(self):
        value = get_value(self)
        own = getattr(self, '_pfdm_own', {}).get(value)
        if own is not None:
            return own
        return texts.own(value) if getattr(self, 'pfdm_choice', False) else value

    def width(self, text, displayof=None):
        return measure(self, show(text), displayof)

    tkinter.Misc._options = shown_options
    tkinter.Misc.cget = own_option
    tkinter.Misc.__getitem__ = own_option
    tkinter.Variable.set = tkinter.Variable.initialize = shown_value
    tkinter.StringVar.get = own_value
    font.Font.measure = width
    from tkinter import ttk
    start = ttk.Combobox.__init__

    def choice_box(self, master=None, **kw):
        start(self, master, **kw)
        variable = kw.get('textvariable')
        if variable is not None:        # the person picks one of the program's own words
            variable.pfdm_choice = True
            set_value(variable, show(texts.own(get_value(variable))))

    ttk.Combobox.__init__ = choice_box
    return True
