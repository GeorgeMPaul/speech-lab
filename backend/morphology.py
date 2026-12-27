"""
Morphological analysis (SALT-style) for English and Tamil.

Given a transcript, the text is segmented into utterances and each word is
analysed morphologically. For every utterance we report the words with their
part of speech, lemma, tense and morphological features, plus noun/verb
counts. A SALT-style summary (utterance count, total words, MLU, TTR,
noun:verb ratio, tense distribution) is computed over the whole sample —
modelled on the Standard Measures report of the SALT software
(https://www.saltsoftware.com/) and standard morphological analysis in NLP.

Engines:
  * English  — spaCy (en_core_web_sm), POS + morphological features.
  * Tamil    — "stanza": Stanza's neural Tamil (UD) pipeline. Default.
             — "thamizhi": ThamizhiMorph Foma FSTs (see thamizhi.py).

Models are lazily loaded and downloaded on first use (one-time; afterwards
everything runs offline, in keeping with the rest of Speech Elf).
"""

import re
import threading

import marks
import tamil_verbs

TAMIL_RANGE = re.compile(r"[஀-௿]")

# Sentence-final punctuation (Western + Tamil texts use the same marks).
_SENT_SPLIT = re.compile(r"(?<=[.!?…])\s+")
# Optional SALT-style speaker prefix, e.g. "C:", "S1:" or "Patient:" at line start.
_SPEAKER_RE = re.compile(r"^([A-Za-z][A-Za-z0-9]{0,11})\s*:\s+(?=\S)")

_TOKEN_RE = re.compile(r"[\w஀-௿']+", re.UNICODE)

POS_LABELS = {
    "NOUN": "noun", "PROPN": "proper noun", "VERB": "verb",
    "AUX": "auxiliary verb", "PRON": "pronoun", "ADJ": "adjective",
    "ADV": "adverb", "ADP": "adposition", "DET": "determiner",
    "NUM": "number", "CCONJ": "conjunction", "SCONJ": "conjunction",
    "PART": "particle", "INTJ": "interjection", "SYM": "symbol",
    "X": "other", "PUNCT": "punctuation",
}

NOUN_UPOS = {"NOUN", "PROPN"}
VERB_UPOS = {"VERB", "AUX"}

_lock = threading.Lock()
_spacy_nlp = None
_stanza_nlp = None


def detect_language(text: str) -> str:
    return "ta" if TAMIL_RANGE.search(text) else "en"


def split_utterances(text: str, mazes: bool = False) -> list[dict]:
    """Split a transcript into utterances.

    Utterance boundaries: line breaks, and sentence-final punctuation
    (. ! ? …) within a line. SALT-style speaker prefixes ("C:", "MOT:")
    are detected and reported separately. With `mazes`, "text" is what counts and
    "left_out" lists the fillers, repeats and broken-off words taken out of it.
    """
    utterances = []
    for line in marks.without(marks.transcript(text)).splitlines():
        line = line.strip()
        if not line:
            continue
        speaker = None
        m = _SPEAKER_RE.match(line)
        if m:
            speaker = m.group(1)
            line = line[m.end():].strip()
        for part in _SENT_SPLIT.split(line):
            part = part.strip()
            if not part:
                continue
            utt = {"text": part, "speaker": speaker}
            if mazes:
                words = part.split()
                why = marks.mazes(words)
                utt["said"] = part
                utt["left_out"] = [{"word": w.strip(".,!?…"), "why": y} for w, y in zip(words, why) if y]
                utt["text"] = " ".join(w for w, y in zip(words, why) if not y)
            utterances.append(utt)
    return utterances


# ---------------------------------------------------------------- English —

def _get_spacy():
    global _spacy_nlp
    with _lock:
        if _spacy_nlp is None:
            import spacy
            try:
                _spacy_nlp = spacy.load("en_core_web_sm", exclude=["ner"])
            except OSError:
                # One-time model download (~13 MB), then load.
                from spacy.cli import download as spacy_download
                spacy_download("en_core_web_sm")
                _spacy_nlp = spacy.load("en_core_web_sm", exclude=["ner"])
    return _spacy_nlp


def _en_bound_morphemes(tok) -> int:
    """Count inflectional bound morphemes, SALT-style.

    Plural -s, past -ed, participle -en/-ed, progressive -ing, 3rd-person -s,
    comparative -er, superlative -est — counted only when the surface form
    actually differs from the lemma (so irregulars like "ran" still count,
    but "sheep" as plural of "sheep" does not double-count).
    """
    inflected = tok.lemma_.lower() != tok.text.lower()
    if tok.tag_ in ("NNS", "NNPS", "VBD", "VBN", "VBG", "VBZ",
                    "JJR", "JJS", "RBR", "RBS"):
        return 1 if inflected else 0
    return 0


def _analyze_en(utterances: list[dict]) -> list[dict]:
    nlp = _get_spacy()
    results = []
    for utt in utterances:
        doc = nlp(utt["text"])
        words = []
        extra_morphemes = 0
        for tok in doc:
            if tok.is_space or tok.is_punct:
                continue
            if tok.tag_ == "POS":  # possessive clitic 's — a bound morpheme
                extra_morphemes += 1
                continue
            upos = tok.pos_
            # Tense sits on one word of the verb: "were" in "were eaten", "will" in "will go".
            tense = {"VBD": "Past", "VBZ": "Present", "VBP": "Present"}.get(tok.tag_)
            if tok.tag_ == "MD" and tok.lower_ in ("will", "shall", "wo", "sha", "'ll", "’ll"):
                tense = "Future"
            words.append({
                "word": tok.text,
                "lemma": tok.lemma_,
                "upos": upos,
                "pos": POS_LABELS.get(upos, upos.lower()),
                "tense": tense,
                "features": str(tok.morph) or None,
                "morphemes": 1 + _en_bound_morphemes(tok),
                # The second part of "don't", "she'll" or "cannot" is not a word of its own.
                "part": bool(words) and tok.i > 0 and not doc[tok.i - 1].whitespace_
                        and not doc[tok.i - 1].is_punct,
            })
        results.append(_summarize_utterance(utt, words, extra_morphemes))
    return results


# ------------------------------------------------------------ Tamil/stanza —

def _get_stanza():
    global _stanza_nlp
    with _lock:
        if _stanza_nlp is None:
            import stanza
            try:
                _stanza_nlp = stanza.Pipeline(
                    lang="ta", processors="tokenize,pos,lemma",
                    tokenize_no_ssplit=True, download_method=None,
                    verbose=False,
                )
            except Exception:
                # One-time model download, then load.
                stanza.download("ta", verbose=False)
                _stanza_nlp = stanza.Pipeline(
                    lang="ta", processors="tokenize,pos,lemma",
                    tokenize_no_ssplit=True, verbose=False,
                )
    return _stanza_nlp


def _english_line(utt: dict) -> list[dict]:
    """A line in English inside a Tamil transcript. The Tamil total has no morphemes."""
    try:
        done = _analyze_en([utt])
    except Exception:  # the English model isn't on this computer
        words = [{"word": w, "lemma": w, "upos": "X", "pos": "other", "tense": None,
                  "features": None, "morphemes": None} for w in _TOKEN_RE.findall(utt["text"])]
        return [_summarize_utterance(utt, words, 0)]
    return done


def _analyze_ta_stanza(utterances: list[dict]) -> list[dict]:
    nlp = _get_stanza()
    results = []
    for utt in utterances:
        if not TAMIL_RANGE.search(utt["text"]) and re.search(r"[A-Za-z]", utt["text"]):
            results += _english_line(utt)
            continue
        # Without a full stop Stanza takes the last word for one.
        doc = nlp(re.sub(r"[\s.!?…]*$", "", utt["text"]) + " .") if utt["text"].strip() else None
        words = []
        found = [w for sent in (doc.sentences if doc else []) for w in sent.words
                 if re.search(r"\w", w.text)]
        for w in found:
            pronoun = w.text in tamil_verbs.PRONOUNS
            verb, tense = (False, None) if pronoun else tamil_verbs.tense(
                w.text, w.upos in VERB_UPOS, last=w is found[-1])
            upos = "PRON" if pronoun else "VERB" if verb and w.upos not in VERB_UPOS else w.upos
            if upos == "PUNCT":
                upos = "X"
            words.append({
                "word": w.text,
                "lemma": w.lemma or w.text,
                "upos": upos,
                "pos": POS_LABELS.get(upos, (upos or "").lower()),
                "tense": tense,
                "features": re.sub(r"Tense=\w+\|?", "", w.feats or "").strip("|") or None,
                "morphemes": None,  # not derivable from UD feats reliably
            })
        results.append(_summarize_utterance(utt, words, 0))
    return results


# ---------------------------------------------------------- Tamil/thamizhi —

def _analyze_ta_thamizhi(utterances: list[dict]) -> list[dict]:
    import thamizhi

    all_tokens = []
    per_utt_tokens = []
    for utt in utterances:
        toks = [t for t in _TOKEN_RE.findall(utt["text"]) if t]
        per_utt_tokens.append(toks)
        all_tokens.extend(toks)

    lookup = thamizhi.analyze_words(all_tokens)

    results = []
    for utt, toks in zip(utterances, per_utt_tokens):
        words = []
        for t in toks:
            info = lookup.get(t) or {}
            pos = info.get("pos", "unknown")
            upos = {"noun": "NOUN", "verb": "VERB", "pronoun": "PRON",
                    "adjective": "ADJ", "adverb": "ADV"}.get(pos, "X")
            words.append({
                "word": t,
                "lemma": info.get("lemma", t),
                "upos": upos,
                "pos": pos,
                "tense": info.get("tense"),
                "features": "+".join(info.get("tags", [])) or None,
                "morphemes": info.get("morphemes"),
                "analysis": info.get("analysis"),
            })
        results.append(_summarize_utterance(utt, words, 0))
    return results


# ------------------------------------------------------------- aggregation —

def _summarize_utterance(utt: dict, words: list[dict], extra_morphemes: int) -> dict:
    nouns = sum(1 for w in words if w["upos"] in NOUN_UPOS or w["pos"] == "noun")
    verbs = sum(1 for w in words if w["upos"] in VERB_UPOS or w["pos"] == "verb")
    tenses = {}
    for w in words:
        if w["tense"]:
            tenses[w["tense"]] = tenses.get(w["tense"], 0) + 1
    morpheme_counts = [w.get("morphemes") for w in words]
    morphemes = (
        sum(m for m in morpheme_counts if m) + extra_morphemes
        if any(m for m in morpheme_counts) else None
    )
    return {
        "text": utt.get("said", utt["text"]),
        "speaker": utt.get("speaker"),
        "words": words,
        "left_out": utt.get("left_out", []),
        "word_count": sum(1 for w in words if not w.get("part")),
        "noun_count": nouns,
        "verb_count": verbs,
        "tenses": tenses,
        "morpheme_count": morphemes,
    }


def _whole_words(words: list[dict]) -> list[str]:
    out: list[str] = []
    for w in words:
        if w.get("part") and out:
            out[-1] += w["word"].lower()
        else:
            out.append(w["word"].lower())
    return out


def _summarize(utterances: list[dict]) -> dict:
    left_out = sum(len(u["left_out"]) for u in utterances)
    utterances = [u for u in utterances if u["words"]]  # only "uh": not an utterance
    n_utts = len(utterances)
    total_words = sum(u["word_count"] for u in utterances)
    total_nouns = sum(u["noun_count"] for u in utterances)
    total_verbs = sum(u["verb_count"] for u in utterances)

    tense_dist = {}
    for u in utterances:
        for t, c in u["tenses"].items():
            tense_dist[t] = tense_dist.get(t, 0) + c

    all_words = [w for u in utterances for w in _whole_words(u["words"])]
    ttr = round(len(set(all_words)) / len(all_words), 3) if all_words else 0.0

    morphemes = [u["morpheme_count"] for u in utterances]
    mlu_morphemes = (
        round(sum(m for m in morphemes if m is not None) / n_utts, 2)
        if n_utts and all(m is not None for m in morphemes) else None
    )

    return {
        "utterance_count": n_utts,
        "total_words": total_words,
        "total_nouns": total_nouns,
        "total_verbs": total_verbs,
        "noun_verb_ratio": round(total_nouns / total_verbs, 2) if total_verbs else None,
        "mlu_words": round(total_words / n_utts, 2) if n_utts else 0.0,
        "mlu_morphemes": mlu_morphemes,
        "type_token_ratio": ttr,
        "tense_distribution": tense_dist,
        "left_out": left_out,
    }


LONG_LINE = 15  # words: a line of this length without full stops is probably several sentences


def _notes(utterances: list[dict]) -> list[str]:
    long = sum(1 for u in utterances if u["word_count"] >= LONG_LINE and not re.search(r"[.!?,]", u["text"]))
    return [f"Lines with {LONG_LINE} or more words and no punctuation: {long}. Where a line is really "
            "several sentences, start each on a new line. Otherwise the MLU is too high."] if long else []


def analyze(text: str, language: str = "auto", tamil_engine: str = "stanza",
            leave_out: bool = True) -> dict:
    """Full morphological analysis of a transcript.

    Returns:
        {
          "language": "en" | "ta",
          "engine":   "spacy" | "stanza" | "thamizhi",
          "utterances": [ {text, speaker, words[], word_count, noun_count,
                           verb_count, tenses{}, morpheme_count}, ... ],
          "speakers": [ {speaker, summary}, ... ] if there is more than one,
          "notes":    [ ... ] what to check before using the figures,
          "summary":  { utterance_count, total_words, total_nouns,
                        total_verbs, noun_verb_ratio, mlu_words,
                        mlu_morphemes, type_token_ratio, tense_distribution }
        }
    """
    lang = detect_language(text) if language == "auto" else language
    if lang not in ("en", "ta"):
        raise ValueError(f"Unsupported language: {lang}")

    utterances = split_utterances(text, mazes=leave_out)
    if not utterances:
        raise ValueError("No utterances found in the text.")

    if lang == "en":
        engine = "spacy"
        analyzed = _analyze_en(utterances)
    elif tamil_engine == "thamizhi":
        engine = "thamizhi"
        analyzed = _analyze_ta_thamizhi(utterances)
    else:
        engine = "stanza"
        analyzed = _analyze_ta_stanza(utterances)

    who_speaks = list(dict.fromkeys(u["speaker"] for u in analyzed))
    return {
        "language": lang,
        "engine": engine,
        "utterances": analyzed,
        "summary": _summarize(analyzed),
        "speakers": [{"speaker": who, "summary": _summarize([u for u in analyzed if u["speaker"] == who])}
                     for who in who_speaks] if len(who_speaks) > 1 else [],
        "notes": _notes(analyzed),
    }
