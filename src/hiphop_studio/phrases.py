"""Phrase tables: every Brief choice maps to a fixed, tested phrase, so "bell" never turns into
"glockenspiel" and free wording never reaches the model unfiltered. Edit phrases here, listen, and
keep what works. Every phrase must pass the banned-word filter (tests enforce it)."""

from __future__ import annotations

from dataclasses import dataclass, field

from .brief import Subgenre

SUBGENRE_LABELS: dict[str, str] = {
    "boom_bap": "Boom bap",
    "trap": "Trap",
    "drill_uk": "Drill (UK)",
    "drill_ny": "Drill (NY)",
    "plugg": "Plugg",
    "rage": "Rage",
    "phonk": "Phonk",
    "lofi": "Lo-fi",
    "west_coast": "West Coast",
    "melodic_trap": "Melodic trap",
}

GENRE_PHRASE: dict[str, str] = {
    "boom_bap": "boom bap hip-hop beat, dusty 90s New York sound",
    "trap": "dark trap beat, modern trap production",
    "drill_uk": "UK drill beat, cold and menacing",
    "drill_ny": "Brooklyn drill beat, aggressive and menacing",
    "plugg": "plugg beat, soft and melodic, sparse, minor key",
    "rage": "rage beat, distorted heavy synths, aggressive energy",
    "phonk": "Memphis phonk beat, gritty, saturated, tape-worn",
    "lofi": "lo-fi hip-hop beat, mellow, tape-warm",
    "west_coast": "West Coast hip-hop beat, G-funk influenced, laid-back",
    "melodic_trap": "melodic trap beat, emotional and atmospheric",
}

PRODUCTION_PHRASE: dict[str, str] = {
    "boom_bap": "punchy sampled drums, vinyl crackle, warm analog mix",
    "trap": "hard-hitting, spacious mix, heavy low end",
    "drill_uk": "dry hard-hitting mix, heavy low end, sparse space between hits",
    "drill_ny": "hard-hitting mix, heavy low end, gritty",
    "plugg": "clean airy mix, soft pads, light low end",
    "rage": "loud saturated mix, heavy low end, wide stereo synths",
    "phonk": "lo-fi saturated mix, cowbell and distorted bass, heavy low end",
    "lofi": "soft tape saturation, vinyl noise, relaxed mix",
    "west_coast": "smooth warm mix, deep bass, wide synths",
    "melodic_trap": "wide lush mix, heavy low end, emotional atmosphere",
}

DRUM_TEXTURE: dict[str, str] = {
    "boom_bap": "dusty punchy kick",
    "lofi": "soft dusty kick",
    "west_coast": "tight punchy kick",
    "phonk": "hard distorted kick",
    "rage": "hard distorted kick",
}  # other subgenres: no extra texture

BACKBEAT_PHRASE = {"clap": "crisp hard clap", "snare": "tight cracking snare"}
HATS_PHRASE = {
    "eighths": "steady 8th-note hi-hats",
    "sixteenths": "16th-note hi-hats",
    "triplet_rolls": "triplet hi-hat rolls",
    "drill_slides": "sliding drill hi-hat patterns",
}
BASS_PHRASE = {
    "long": "long heavy 808 bass",
    "sliding": "sliding 808 glides",
    "distorted": "distorted 808",
    "none": "round electric bass line, no 808",
}
KEY_COLOUR_PHRASE = {
    "dark_minor": "dark minor key, heavy and menacing",
    "phrygian_dark": "dark minor key, tense, cold and menacing",
    "soulful_major": "major key, warm soulful chords, mellow",
}
# Soul-leaning subgenres get a moodier, less menacing wording for the same minor key.
SOUL_KEY_COLOUR_PHRASE = {
    "dark_minor": "minor key, moody and gritty",
    "phrygian_dark": "minor key, moody and tense",
    "soulful_major": "major key, warm soulful chords, mellow",
}
SOUL_FAMILY = {"boom_bap", "lofi", "west_coast"}


def key_colour_phrase(colour: str, subgenre: str) -> str:
    table = SOUL_KEY_COLOUR_PHRASE if subgenre in SOUL_FAMILY else KEY_COLOUR_PHRASE
    return table[colour]


def feel_phrase(bpm: int, feel: str, backbeat: str) -> str:
    hit = {"clap": "clap", "snare": "snare"}[backbeat]
    if feel == "half_time":
        return f"{bpm} BPM, half-time feel, {hit} on beat 3"
    if feel == "double_time":
        return f"{bpm} BPM, double-time feel, {hit} on beats 2 and 4, rapid hi-hats"
    return f"{bpm} BPM, {hit} on beats 2 and 4"


def groove_phrase(swing: int) -> str:
    """Swing is never written as a word: "swing" pulled takes toward kids' and game music."""
    if swing < 15:
        return "straight, tight grid"
    if swing < 40:
        return "slightly loose groove"
    return "laid-back, loose drum groove"


# Section tags for whole-song generation. They go in the lyrics field, which is where ACE-Step
# reads song structure; the wording after the dash steers the energy of that part.
SECTION_TAG: dict[str, str] = {
    "intro": "[Intro - instrumental, sparse, building]",
    "verse": "[Verse - instrumental, steady groove, space for a rapper]",
    "hook": "[Chorus - instrumental, full energy, big]",
    "bridge": "[Bridge - instrumental, stripped back]",
    "outro": "[Outro - instrumental, winding down]",
}
SECTION_LABELS: dict[str, str] = {
    "intro": "Intro", "verse": "Verse", "hook": "Hook", "bridge": "Bridge", "outro": "Outro",
}  # fmt: skip


# --- vocals (R4) ---------------------------------------------------------------------------------
# One voice per song: the description is chosen once on the Brief and added to every vocal job.
VOICE_PRESETS: dict[str, tuple[str, str]] = {
    "deep_male": ("Deep male rap", "deep male rapper, low voice, confident, close microphone"),
    "raspy_male": ("Raspy male rap", "raspy male rapper, gritty voice, intense"),
    "melodic_male": ("Melodic male", "male melodic rap singer, smooth voice, autotuned feel"),
    "female_rap": ("Female rap", "female rapper, clear strong voice, confident"),
    "female_melodic": ("Female melodic", "female singer rapper, smooth melodic voice"),
}
DEFAULT_VOICE = "deep_male"

LEAD_DELIVERY: dict[str, tuple[str, str]] = {
    "flow": ("Steady flow", "rap vocal with a steady confident flow"),
    "energy": ("High energy", "high energy aggressive rap vocal, punchy"),
    "double": ("Doubled lines", "rap vocal with doubled lines, layered and thick"),
}
ADLIB_DENSITY: dict[str, tuple[str, str]] = {
    "sparse": ("Sparse", "a few short ad-libs"),
    "busy": ("Busy", "frequent short ad-libs after almost every line"),
}
ADLIB_DELIVERY: dict[str, tuple[str, str]] = {
    "echo": ("Echo last words", "ad-libs echoing the last word of each line"),
    "call_response": ("Call and response", "ad-libs answering the lead like a call and response"),
    "hype": ("Hype", "hype ad-libs, shouts and short exclamations"),
}
VOCALISM_KIND: dict[str, tuple[str, str, str]] = {
    "ooh": ("Oohs", "soft sustained ooh vocals", "ooh, ooh, ooh"),
    "hum": ("Hums", "closed-mouth humming vocal", "mm, hmm, mm"),
    "chant": ("Chant", "group chant, shouted hey", "hey! hey! hey!"),
    "chop": ("Vocal chops", "short chopped vocal syllables", "ah, ah, ah"),
}
VOCALISM_DELIVERY: dict[str, tuple[str, str]] = {
    "dry": ("Dry", "dry close vocal"),
    "airy": ("Airy", "airy reverberant vocal"),
    "pitch_up": ("Pitched up", "pitched up vocal"),
    "pitch_down": ("Pitched down", "pitched down vocal, deep"),
}
LYRIC_TAG: dict[str, str] = {
    "intro": "Intro", "verse": "Verse", "hook": "Chorus", "bridge": "Bridge", "outro": "Outro",
}  # fmt: skip


@dataclass(frozen=True)
class InstrumentDef:
    label: str
    group: str
    phrase: str  # default phrase
    by_subgenre: dict[str, str] = field(default_factory=dict)

    def for_subgenre(self, subgenre: str) -> str:
        return self.by_subgenre.get(subgenre, self.phrase)


def _drill(**kw: str) -> dict[str, str]:
    return {"drill_uk": kw["v"], "drill_ny": kw["v"]}


INSTRUMENTS: dict[str, InstrumentDef] = {
    "piano": InstrumentDef(
        "Piano",
        "Keys",
        "piano, minor key",
        {
            "trap": "sparse dark minor-key piano",
            "drill_uk": "cold dark piano, sparse",
            "drill_ny": "cold dark piano, sparse",
            "boom_bap": "warm soulful piano chops",
            "lofi": "mellow worn piano",
            "melodic_trap": "emotional piano melody",
        },
    ),
    "rhodes": InstrumentDef(
        "Rhodes",
        "Keys",
        "Rhodes electric piano",
        {
            "lofi": "warm mellow Rhodes chords",
            "boom_bap": "warm Rhodes chords",
            "west_coast": "smooth Rhodes chords",
        },
    ),
    "organ": InstrumentDef(
        "Organ", "Keys", "dark organ", {"boom_bap": "soulful organ", "west_coast": "smooth organ"}
    ),
    "strings_section": InstrumentDef(
        "Strings section",
        "Strings",
        "string section",
        {
            "boom_bap": "warm sampled string section",
            "lofi": "soft sampled string section",
            "drill_uk": "staccato orchestral strings, dark",
            "drill_ny": "staccato orchestral strings, dark",
            "trap": "dark cinematic strings",
        },
    ),
    "violin": InstrumentDef("Violin", "Strings", "solo violin, minor key"),
    "cello": InstrumentDef("Cello", "Strings", "low cello, dark"),
    "pizzicato": InstrumentDef(
        "Pizzicato strings",
        "Strings",
        "pizzicato strings",
        {"drill_uk": "dark pizzicato strings", "drill_ny": "dark pizzicato strings"},
    ),
    "harp": InstrumentDef("Harp", "Strings", "plucked harp, minor key, soft"),
    "trumpet": InstrumentDef("Trumpet", "Brass and winds", "muted trumpet, minor key"),
    "horn_section": InstrumentDef(
        "Horn section",
        "Brass and winds",
        "sampled horn section",
        {"boom_bap": "punchy sampled horn section", "west_coast": "smooth horn stabs"},
    ),
    "sax": InstrumentDef("Sax", "Brass and winds", "smoky saxophone"),
    "flute": InstrumentDef(
        "Flute",
        "Brass and winds",
        "breathy flute, minor key",
        {"lofi": "mellow breathy flute", "boom_bap": "sampled flute line"},
    ),
    "guitar_clean": InstrumentDef(
        "Clean electric guitar",
        "Guitar",
        "clean electric guitar, reverb",
        {"melodic_trap": "clean electric guitar, reverb, emotional"},
    ),
    "guitar_acoustic": InstrumentDef("Acoustic guitar", "Guitar", "acoustic guitar, minor key"),
    "guitar_nylon": InstrumentDef(
        "Nylon guitar",
        "Guitar",
        "nylon-string guitar, mellow",
        {"lofi": "mellow nylon-string guitar"},
    ),
    "synth_lead": InstrumentDef(
        "Synth lead",
        "Synth",
        "dark synth lead",
        {"west_coast": "G-funk synth lead, portamento", "rage": "distorted heavy synth lead"},
    ),
    "pad": InstrumentDef("Pad", "Synth", "dark atmospheric pad"),
    "pluck": InstrumentDef("Pluck", "Synth", "dark synth pluck"),
    "bells": InstrumentDef(
        "Bells",
        "Synth",
        "soft bell melody, minor key",
        {
            "trap": "sparse dark bell melody, low velocity, minor key",
            "drill_uk": "sparse dark bell melody, minor key",
            "drill_ny": "sparse dark bell melody, minor key",
            "plugg": "soft bell melody, minor key",
            "phonk": "sparse dark bell melody, minor key",
        },
    ),
    "choir": InstrumentDef(
        "Choir",
        "Voice",
        "low choir pad, dark",
        {"drill_uk": "low male choir pad, dark", "drill_ny": "low male choir pad, dark"},
    ),
}

INSTRUMENT_GROUPS = ["Keys", "Strings", "Brass and winds", "Guitar", "Synth", "Voice"]


@dataclass(frozen=True)
class Preset:
    bpm: int
    feel: str
    swing: int
    key_colour: str
    key_root: str
    backbeat: str
    hats: tuple[str, ...]
    bass808: tuple[str, ...]
    instruments: tuple[str, ...]  # lead first
    loop_bars: int = 4


# BPMs, feel, key colour, 808 and hats follow the plan's starting-presets table; the remaining
# rows are starting points to tune by ear. Roots sit in the 808-friendly range (F to A).
PRESETS: dict[str, Preset] = {
    "trap": Preset(140, "half_time", 0, "dark_minor", "F", "clap",
                   ("sixteenths", "triplet_rolls"), ("long", "sliding"),
                   ("bells", "piano", "pad")),
    "drill_uk": Preset(142, "half_time", 0, "phrygian_dark", "G", "snare",
                       ("drill_slides",), ("sliding",),
                       ("pizzicato", "piano", "choir")),
    "drill_ny": Preset(142, "half_time", 0, "phrygian_dark", "F", "snare",
                       ("drill_slides",), ("sliding",),
                       ("pizzicato", "piano", "choir")),
    "plugg": Preset(145, "half_time", 0, "dark_minor", "A", "clap",
                    ("sixteenths",), ("long",), ("bells", "pad")),
    "rage": Preset(155, "half_time", 0, "dark_minor", "G#", "clap",
                   ("sixteenths", "triplet_rolls"), ("long", "distorted"),
                   ("synth_lead", "pad")),
    "phonk": Preset(140, "half_time", 0, "dark_minor", "F", "snare",
                    ("eighths", "triplet_rolls"), ("distorted",), ("bells", "pad")),
    "boom_bap": Preset(90, "normal", 58, "dark_minor", "D", "snare",
                       ("eighths",), ("none",),
                       ("piano", "horn_section", "strings_section")),
    "lofi": Preset(82, "normal", 60, "soulful_major", "F", "snare",
                   ("eighths",), ("none",), ("rhodes", "guitar_nylon", "flute")),
    "west_coast": Preset(95, "normal", 20, "dark_minor", "G", "snare",
                         ("eighths", "sixteenths"), ("long", "sliding"),
                         ("synth_lead", "rhodes")),
    "melodic_trap": Preset(150, "half_time", 0, "dark_minor", "A", "clap",
                           ("sixteenths",), ("long",),
                           ("guitar_clean", "piano", "pad")),
}  # fmt: skip

DEFAULT_ROOT: dict[str, str] = {k: p.key_root for k, p in PRESETS.items()}

_ = Subgenre  # re-export for type checkers that follow phrases.Subgenre


# ACE-Step track classes for lego and complete, by instrument group. Not every instrument has its
# own class, so each maps to the nearest one and the phrase does the rest.
GROUP_TRACK = {
    "Keys": "keyboard",
    "Strings": "strings",
    "Brass and winds": "brass",
    "Guitar": "guitar",
    "Synth": "synth",
}


def instrument_track(instrument_id: str) -> str:
    inst = INSTRUMENTS[instrument_id]
    if instrument_id == "flute":
        return "woodwinds"
    return GROUP_TRACK.get(inst.group, "synth")
