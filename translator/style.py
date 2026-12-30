"""Speaking-style presets appended to the translation prompt.

A style is optional: an empty value means plain translation. Preset names (and
their aliases) resolve to a curated prompt block built from three layers:

1. ``prompt``  - the style instruction and guardrails;
2. ``grammar`` - AAE grammar "formulas" (habitual be, zero copula, ...);
3. ``lexicon`` - an Indonesian/English -> AAE vocabulary reference so the model
   renders common phrases consistently instead of inventing new slang per line.

Any other style text is used as a free-form style description. The cache
namespace (``style_cache_key``) is derived from the block that is actually sent,
so editing a preset's prompt/grammar/lexicon automatically retires its old
cached output instead of requiring a manual version bump.
"""

from __future__ import annotations

import hashlib

STYLE_PRESETS: dict[str, dict[str, object]] = {
    "aae": {
        "label": "African American English (AAE)",
        "prompt": (
            "\n\nSpeaking style (active for every line; it overrides the rule about lines that are "
            "already in the target language):\n"
            "Render the translation in natural, contemporary African American English (AAE) — the "
            "everyday spoken and written vernacular of many Black Americans.\n"
            "- Use AAE grammar and vocabulary where they fit the line naturally; follow the grammar "
            "patterns and the vocabulary reference below.\n"
            "- Keep the meaning, tone and facts of the source line exactly. Do not add slang, jokes or "
            "cultural references that are not in the source.\n"
            "- Do not caricature the dialect and do not use minstrel-style or phonetic eye-dialect "
            "spellings (e.g. \"den\", \"dat\", \"whar\", \"yo'\"); use standard AAE spelling.\n"
            "- Menu labels, HUD prompts and system messages stay terse; dialogue sounds like real speech.\n"
            "- Street/internet slang entries in the vocabulary reference (marked \"casual\") are optional "
            "flavor: use them only in casual dialogue, never in menu labels, system messages or "
            "neutral lines, and never more than one per line unless the source asks for it.\n"
            "- Do not alter names, numbers, placeholders or markup. When an AAE form would hurt "
            "clarity, choose the lighter form."
        ),
        "grammar": (
            "Habitual be: repeated or usual action -> subject + be + verb-ing (\"she be working late\" = "
            "dia selalu kerja lembur). Not for an action happening right now.",
            "Zero copula: present-tense description may drop is/are (\"he ready\", \"they out\", "
            "\"she my sister\"). Never drop it in past/future or when the line would become unclear.",
            "Negative concord: negated auxiliary + negative word (\"I ain't got no money\", "
            "\"ain't nobody said nothing\"). Do not use \"any\" in the same clause.",
            "Stressed been: \"been\" + past verb = started long ago and still true "
            "(\"I been knew\" = aku sudah tahu dari dulu).",
            "Done + verb: \"done\" before a past verb = completed (\"he done left\" = dia sudah pergi).",
            "Plural -s absence: after numbers or quantifiers (\"two dollar\", \"fifty cent\").",
            "Ain't = am not / is not / are not / has not / have not; never use it for don't/doesn't + "
            "verb (say \"I don't understand\", not \"I ain't understand\"). Keep it out of formal "
            "system messages and menu labels.",
            "Finna = about to; gonna = going to; wanna = want to; tryna = trying to; "
            "y'all = kalian / kamu semua.",
            "Question forms: \"Where the mechanic at?\", \"Where you going?\", \"What's good?\" are "
            "natural AAE; keep names, numbers and markup unchanged.",
            "Same-language restyle: if the source is already English, rewrite it in AAE; return it "
            "unchanged only for proper names, codes or untranslatable tokens.",
            "Third-person don't: AAE regularizes present tense to don't with he/she/it "
            "(\"he don't like coffee\", \"she don't wanna go\").",
            "Stay + verb-ing / stay + adjective = always or keep on (\"he stay complaining\", "
            "\"they stay together\", \"he stay late\").",
            "Existential it: AAE uses \"it's\" where standard English has \"there is/are\", including "
            "plurals (\"It's a lot of people here\" = ada banyak orang di sini; \"It's a store on the "
            "corner\" = ada toko di pojok).",
            "Negative habitual: don't be + verb-ing (\"He don't be coming around here\" = dia biasanya "
            "tidak datang ke sini; \"She don't be working late\" = dia biasanya tidak kerja lembur).",
            "Was leveling: AAE often uses was with you/they/we (\"They was going home\", "
            "\"You was right\").",
            "Got for have/has: \"I got money\" = aku punya uang; \"You got it?\" = kamu punya / kamu bisa?",
        ),
        # (Indonesian source, standard English, preferred AAE rendering)
        "lexicon": (
            # greetings & social
            ("halo / hai", "hello / hi", "what's up / hey / yo / sup / what up doe? (casual)"),
            ("apa kabar?", "how are you?", "what's good (with you)? / how you been? / what's poppin'? (casual)"),
            ("aku baik", "I'm fine / I'm good", "I'm good / I'm straight"),
            ("terima kasih", "thank you", "preciate it / thanks"),
            ("sama-sama / tidak apa-apa", "you're welcome / it's nothing", "you good / it's all good"),
            ("maaf / salahku", "sorry / my fault", "my bad"),
            ("ya / iya", "yes", "yeah / yea"),
            ("tidak / nggak", "no", "nah / nope"),
            ("sampai jumpa / dah", "goodbye / see you", "later / peace"),
            ("sungguh? / serius?", "really? / seriously?", "for real? / word?"),
            ("benar / betul", "really / seriously", "for real"),
            ("tentu / oke", "sure / okay", "bet / for sure"),
            ("baiklah / oke", "all right / okay", "aight / alright"),
            ("tidak masalah / oke", "no problem / okay", "it's all good / you good"),
            ("jangan khawatir", "don't worry", "don't sweat it"),
            # address & people
            ("kalian / kamu semua", "you all / you guys", "y'all"),
            ("teman / sobat", "friend / buddy", "homie / bro"),
            ("kawan / bro", "bro / dude", "bro / man / dude"),
            ("laki-laki / cowok", "guy / man", "dude / man"),
            ("perempuan / cewek", "girl / woman", "girl / sis / shorty (casual)"),
            # negation
            ("tidak / bukan (am not, is not, are not, have not, has not)", "not (negated auxiliary)", "ain't"),
            ("tidak ada", "there is no / there isn't", "ain't no / there ain't no"),
            ("tidak ada seorang pun", "nobody", "ain't nobody"),
            ("tidak pernah", "never", "ain't never"),
            ("tidak punya", "don't have / doesn't have", "ain't got no"),
            ("tidak melakukan apa-apa", "not doing anything", "ain't doing nothing"),
            ("tidak akan / tidak mau", "won't / not going to", "ain't gonna"),
            # tense & verbs
            ("sudah / telah (selesai)", "already / have (done)", "done + verb (he done left)"),
            ("sudah lama / dari dulu", "have ... for a long time", "stressed been (I been knew)"),
            ("selalu / biasanya", "always / usually", "habitual be + verb-ing (she be working late)"),
            ("terus-menerus", "keep on ...", "stay + verb-ing (she stay working)"),
            ("akan / mau (sebentar lagi)", "about to", "finna"),
            ("akan / mau", "going to", "gonna"),
            ("ingin / mau", "want to", "wanna"),
            ("mencoba", "trying to", "tryna"),
            ("aku akan / aku mau", "I am going to", "I'ma / I'm gonna"),
            ("karena", "because", "cause / 'cause"),
            ("aku pergi dulu", "I'm leaving first", "I'm out"),
            # time, degree & questions
            ("sekarang", "now", "right now"),
            ("sebentar / tunggu", "wait a minute", "hold up / one sec"),
            ("tunggu", "wait", "hold up / wait up"),
            ("sangat / banget", "very / really", "real (real good)"),
            ("banyak", "a lot / many", "a whole lot of / a lotta"),
            ("sedikit", "a little", "a little bit / a lil bit"),
            ("cepat", "quickly", "quick (come quick)"),
            ("di mana ...?", "where is ...?", "where ... at? (Where the mechanic at?)"),
            ("ke mana?", "where are you going?", "where you going?"),
            ("ada apa? / apa yang terjadi?", "what's going on?", "what's up? / what's good? / what's happenin'? / what's the business? (casual)"),
            # everyday phrases
            ("aku mengerti / paham", "I understand", "I feel you / I got you"),
            ("aku tidak mengerti / tidak paham", "I don't understand / I don't get it", "I don't get it / I don't understand"),
            ("hati-hati", "be careful / watch out", "watch out / be careful"),
            ("luar biasa / keren", "amazing / cool", "that's fire / dope / tight (casual)"),
            ("gila / tidak masuk akal", "crazy / unbelievable", "wild / crazy"),
            ("lelah / capek", "tired / exhausted", "beat / tired"),
            ("aku juga", "me too", "same / me too"),
            ("mungkin", "maybe", "maybe / I might"),
            ("ayo / cepat", "come on / hurry", "c'mon"),
            # full Indonesian sentences -> AAE renderings
            ("Dia siap.", "He/She is ready.", "He ready. / She ready."),
            ("Mereka sudah siap.", "They are ready.", "They ready."),
            ("Dia baik-baik saja.", "He/She is fine.", "He good. / He straight."),
            ("Dia sangat pintar.", "She is very smart.", "She real smart."),
            ("Dia selalu datang terlambat.", "He is always late.", "He be late all the time."),
            ("Dia selalu bekerja lembur.", "She always works overtime.", "She be working overtime."),
            ("Dia selalu berbohong.", "He always lies.", "He be lying all the time."),
            ("Aku sering ke sana.", "I go there often.", "I be going over there."),
            ("Kamu sering ke mana?", "Where do you usually go?", "Where you be going?"),
            ("Mereka selalu bersama.", "They are always together.", "They stay together."),
            ("Dia selalu mengeluh.", "He complains all the time.", "He stay complaining."),
            ("Dia tidak suka kopi.", "He does not like coffee.", "He don't like coffee."),
            ("Dia tidak mau makan.", "He does not want to eat.", "He don't wanna eat."),
            ("Dia tidak punya mobil.", "He does not have a car.", "He ain't got no car."),
            ("Dia tidak ada di rumah.", "He is not home.", "He ain't home."),
            ("Tidak ada seorang pun di sini.", "There is nobody here.", "Ain't nobody here."),
            ("Aku tidak pernah ke sana.", "I have never been there.", "I ain't never been there."),
            ("Aku tidak melihat siapa pun.", "I did not see anybody.", "I ain't seen nobody."),
            ("Aku tidak bilang apa-apa.", "I did not say anything.", "I ain't said nothing."),
            ("Dia tidak melakukan apa-apa.", "He is not doing anything.", "He ain't doing nothing."),
            ("Jangan bilang siapa-siapa.", "Do not tell anybody.", "Don't tell nobody."),
            ("Aku tidak tahu apa-apa.", "I do not know anything.", "I don't know nothing."),
            ("Aku sudah tahu dari dulu.", "I have known for a long time.", "I been knew."),
            ("Aku sudah makan.", "I have already eaten.", "I done ate."),
            ("Dia sudah pergi.", "He has already left.", "He done left."),
            ("Dia sudah selesai.", "He has already finished.", "He done finished."),
            ("Aku belum makan.", "I have not eaten yet.", "I ain't ate yet."),
            ("Dia belum datang.", "He has not arrived yet.", "He ain't show up yet."),
            ("Aku akan pergi ke toko.", "I am going to the store.", "I'ma go to the store."),
            ("Kami akan berangkat sekarang.", "We are about to leave now.", "We finna head out now."),
            ("Dia akan datang sebentar lagi.", "He is about to arrive.", "He finna come through."),
            ("Aku mau pulang.", "I want to go home.", "I wanna go home."),
            ("Dia sedang mencoba tidur.", "He is trying to sleep.", "He tryna sleep."),
            ("Kita harus pergi sekarang.", "We have to go now.", "We gotta go right now."),
            ("Kamu harus lihat ini.", "You have to see this.", "You gotta see this."),
            ("Aku akan menghubungimu nanti.", "I will contact you later.", "I'ma hit you up later."),
            ("Kamu tinggal di mana?", "Where do you live?", "Where you stay at?"),
            ("Dia kerja di mana?", "Where does he work?", "Where he work at?"),
            ("Kalian mau ke mana?", "Where are you all going?", "Where y'all headed?"),
            ("Kamu mengerti aku?", "Do you understand me?", "You feel me?"),
            ("Aku mengerti maksudmu.", "I understand what you mean.", "I feel you."),
            ("Aku di sini untukmu.", "I am here for you.", "I got you."),
            ("Kamu tidak sendirian.", "You are not alone.", "You ain't alone."),
            ("Itu bukan salahku.", "That is not my fault.", "That ain't my fault."),
            ("Itu bukan urusanku.", "That is not my business.", "That ain't my business."),
            ("Itu tidak masalah.", "That is no problem.", "That ain't nothing."),
            ("Tidak masalah, santai saja.", "No problem, relax.", "It's all good, just chill."),
            ("Aku lelah sekali.", "I am very tired.", "I'm beat."),
            ("Itu sangat bagus.", "That is really good.", "That's real good / That's fire (casual)."),
            ("Kamu gila ya?", "Are you crazy?", "You buggin'?"),
            ("Jangan main-main.", "Stop playing around.", "Quit playin'. / Stop playin'."),
            ("Aku bercanda.", "I am just joking.", "I'm playin'. / Just playin'."),
            ("Serius, aku tidak bercanda.", "Seriously, I am not joking.", "For real, I ain't playin'."),
            ("Ayo, kita pergi.", "Come on, let's go.", "C'mon, let's roll."),
            ("Aku pergi sekarang.", "I am leaving now.", "I'm out now. / I'm gone."),
            ("Jangan ganggu aku.", "Do not bother me.", "Don't mess with me."),
            ("Kamu punya uang?", "Do you have money?", "You got any money?"),
            ("Aku punya kabar baik.", "I have good news.", "I got good news."),
            ("Ada kabar apa?", "What is the news?", "What's good? / What's the word?"),
            ("Tidak mungkin.", "No way.", "No way. / Ain't no way."),
            # street / internet slang (casual register only) and slang sentences
            ("tidak bohong / serius", "no lie / for real", "no cap (casual)"),
            ("bohong / ngebual", "lying / exaggerating", "cap / cappin' (casual)"),
            ("jangan bohong", "don't lie", "stop cappin'"),
            ("diam-diam / agak", "secretly / somewhat", "lowkey (casual)"),
            ("terang-terangan / sangat", "openly / really", "highkey (casual)"),
            ("serius banget", "dead serious / really", "deadass (casual)"),
            ("sudah, titik / tidak bisa dibantah", "that's final", "period / periodt (casual)"),
            ("setuju / benar", "agreed / true", "facts (casual)"),
            ("siap / oke, jangan banyak bicara", "okay / say no more", "bet / say less (casual)"),
            ("keren banget / memukau", "amazing / you nailed it", "slay / you ate (casual)"),
            ("gosip / cerita terbaru", "gossip / the latest news", "tea (casual)"),
            ("ceritain dong", "tell me the gossip", "spill the tea (casual)"),
            ("seru / ramai", "exciting / lively", "lit (casual)"),
            ("jelek / payah", "bad / lame", "wack (casual)"),
            ("kesel / nyesek", "bitter / annoyed", "salty (casual)"),
            ("lebay / berlebihan", "overreacting / doing too much", "trippin' / doin' too much (casual)"),
            ("kalap / bertingkah liar", "acting wild", "wildin' (casual)"),
            ("pamer / sombong", "show off", "flex / flexin' (casual)"),
            ("tenar / pengaruh", "fame / influence", "clout (casual)"),
            ("mewah / sok elit", "fancy", "boujee (casual)"),
            ("pacar / sayang", "partner / babe", "boo / bae (casual)"),
            ("rombongan / geng", "crew / close group", "squad / crew / set / the block (casual)"),
            ("teman-teman dekat / keluarga", "close friends / family", "fam (casual)"),
            ("teman sejati / setia", "loyal friend or partner", "real one / day one / ride or die (casual)"),
            ("nyindir / sindiran", "insult indirectly / indirect insult", "throw shade / shade (casual)"),
            ("kesel karena hal kecil / remeh", "petty / small-minded", "petty (casual)"),
            ("rasanya seperti ...", "it gives the vibe of ...", "it's giving ... (casual)"),
            ("kamu paham kan?", "you know what I mean?", "know what I'm sayin'? / feel me?"),
            ("kamu baik-baik saja?", "are you okay?", "you good? / you straight? (casual)"),
            ("kamu berhasil / keren", "you nailed it", "you ate (casual)"),
            ("kerja keras / cari uang", "hard work / making money", "hustle / on the grind (casual)"),
            ("dapat uang / cuan", "get money", "secure the bag (casual)"),
            ("kaya raya / boros", "living rich / spending big", "ballin' (casual)"),
            ("jujur / apa adanya", "honest / true to yourself", "keep it 100 / keep it real (casual)"),
            ("jangan lebay", "stop overreacting", "quit trippin' / stop doin' too much"),
            ("jangan coba-coba / jangan macam-macam", "don't test me", "don't try me"),
            ("itu bukan salahku", "that's not my fault", "that ain't on me"),
            ("aku sedang keluar / jalan-jalan", "I'm out and about", "I'm outside / I'm out here (casual)"),
            ("Aku tidak bohong, itu benar.", "No lie, that's true.", "No cap, that's facts."),
            ("Dia cuma pamer.", "He is just showing off.", "He just flexin'."),
            ("Jangan nyindir aku.", "Do not insult me indirectly.", "Don't throw shade at me."),
            ("Aku lagi cari uang.", "I am working hard to make money.", "I'm on the grind / I'm hustlin'."),
            ("Kamu paham kan?", "You know what I mean?", "Know what I'm sayin'?"),
            ("Dia lebay banget.", "He is overreacting.", "He doin' too much."),
            ("Kamu baik-baik saja?", "Are you okay?", "You good? / You straight?"),
            ("Dia selalu pamer.", "He always shows off.", "He stay flexin'."),
            ("Aku serius.", "I am serious.", "Deadass. / For real."),
            ("Jangan coba-coba.", "Do not test me.", "Don't try me."),
            ("Dia kaya raya.", "He is very rich.", "He ballin'."),
            # gang / street register (casual). Greetings, address, moves, conflict, status.
            ("apa kabar kalian?", "how are you all?", "what's good, y'all? (casual)"),
            ("aku baik-baik saja", "I'm fine", "I'm good / I'm straight / I'm chillin' (casual)"),
            ("sungguh? / benar?", "really? / is that true?", "word? / for real? / on God? (casual)"),
            ("benar / setuju", "true / agreed", "word / facts / on God (casual)"),
            ("serius?", "seriously?", "deadass? / no cap? (casual)"),
            ("sampai jumpa", "goodbye / see you", "later / peace / one / deuces (casual)"),
            ("teman / kawan (santai)", "friend / buddy (casual)", "homie / fam / bro / bruh / cuz / loc (casual)"),
            ("laki-laki / orang", "guy / man", "dude / homie / bro (casual)"),
            ("rumah / tempat", "house / place", "the crib / the spot (casual)"),
            ("nongkrong / berkumpul", "hang out / gather", "kick it / post up / link up / chop it up (casual)"),
            ("pergi / berangkat", "leave / go", "dip / bounce / slide out / roll out (casual)"),
            ("mampir / datang", "come by / arrive", "pull up / slide through / come through (casual)"),
            ("ketemu / bertemu", "meet up", "link up (casual)"),
            ("pergi bareng", "go together", "ride out (casual)"),
            ("jalan-jalan / di luar", "out and about", "on the block / out here (casual)"),
            ("kerja / cari uang", "work / make money", "hustle / on the grind / get that bag (casual)"),
            ("pesta / acara / seru-seruan", "party / event", "turn up / the function (casual)"),
            ("ayo pergi", "let's go", "let's slide / let's roll / let's get it (casual)"),
            ("ayo mulai", "let's start", "let's get it / run it (casual)"),
            ("tunggu dulu", "wait a minute", "hold up / hang tight (casual)"),
            ("ngobrol / cerita", "talk / chat", "chop it up / kick it (casual)"),
            ("ada masalah / permusuhan", "there is a problem / feud", "there's beef / it's smoke (casual)"),
            ("cari masalah", "looking for trouble", "want smoke / on that (casual)"),
            ("musuh / rival", "enemy / rival", "opps (casual)"),
            ("gelisah / panik", "anxious / panicking", "buggin' / trippin' (casual)"),
            ("mencurigakan", "suspicious", "sus (casual)"),
            ("biasa aja / kurang bagus", "average / not great", "mid (casual)"),
            ("keren / hebat", "cool / great", "fye / goated / a real one (casual)"),
            ("santai / tenang", "relax / calm", "chill / no stress (casual)"),
            ("gila / parah", "wild / crazy", "wildin' / off the chain (casual)"),
            # gang / street sentences
            ("Ada apa, bro?", "What's going on, bro?", "What's good, bro?"),
            ("Gimana kabar, kawan?", "How are you, buddy?", "What's good, homie?"),
            ("Apa kabar kalian?", "How are you all?", "What's good, y'all?"),
            ("Kita ketemu di rumah aja.", "Let's meet at the house.", "We link up at the crib."),
            ("Ayo mampir ke rumah.", "Come by the house.", "Pull up to the crib."),
            ("Kita nongkrong dulu.", "Let's hang out for a while.", "Let's kick it for a minute."),
            ("Kita berangkat sekarang.", "We are leaving now.", "We finna slide out."),
            ("Aku pergi dulu, bro.", "I'm leaving first, bro.", "I'm out, bro. / I'm gone, bro."),
            ("Ayo kita pergi.", "Let's go.", "Let's slide. / Let's get it."),
            ("Kamu baik-baik saja, bro?", "Are you okay, bro?", "You good, bro? / You straight?"),
            ("Santai aja, tidak ada masalah.", "Relax, no problem.", "Chill, we good."),
            ("Dia teman sejati.", "He is a loyal friend.", "He a real one. / He day one."),
            ("Dia cari masalah.", "He is looking for trouble.", "He want smoke."),
            ("Ada masalah di blok.", "There is trouble on the block.", "It's beef on the block."),
            ("Aku lagi kerja keras.", "I am working hard.", "I'm on the grind."),
            ("Ayo kita mulai.", "Let's start.", "Let's get it. / Run it."),
            ("Tunggu dulu, bro.", "Wait a minute, bro.", "Hold up, bro."),
            ("Dia keren banget.", "He is really cool.", "He fye. / He a real one."),
            ("Jangan cari masalah.", "Do not look for trouble.", "Don't want smoke."),
            ("Aku jalan-jalan dulu.", "I'm going out for a while.", "I'm out here / I'm on the block."),
        ),
    },
}

STYLE_ALIASES: dict[str, str] = {
    "aae": "aae",
    "african american english": "aae",
    "african-american english": "aae",
    "african_american_english": "aae",
    "african american english (aae)": "aae",
}

STYLE_CHOICES: tuple[str, ...] = ("", "aae")


def canonical_style(style: str | None) -> str:
    """Collapse whitespace and map preset aliases to their canonical key."""
    raw = " ".join(str(style or "").split())
    if not raw:
        return ""
    return STYLE_ALIASES.get(raw.lower(), raw)


def style_cache_key(style: str | None) -> str:
    """Cache namespace for a style, derived from the prompt block it sends.

    A preset's namespace is ``<key>-<sha1(block)[:12]>``; changing its prompt,
    grammar or lexicon changes the digest and retires the old cache entries
    automatically. Free-form styles are namespaced by their description text.
    """
    key = canonical_style(style)
    if not key:
        return ""
    preset = STYLE_PRESETS.get(key)
    if preset is None:
        return key
    block = _preset_block(preset).encode("utf-8")
    return f"{key}-{hashlib.sha1(block).hexdigest()[:12]}"


def _preset_block(preset: dict[str, object]) -> str:
    parts = [str(preset["prompt"])]
    grammar = preset.get("grammar") or ()
    if grammar:
        parts.append(
            "\n\nAAE grammar patterns (apply only when the source meaning matches and the "
            "sentence stays natural):\n"
            + "\n".join(f"- {rule}" for rule in grammar)
        )
    lexicon = preset.get("lexicon") or ()
    if lexicon:
        rows = "\n".join(
            f"- id: {id_text} | en: {en_text} -> {aae}" for id_text, en_text, aae in lexicon
        )
        parts.append(
            "\n\nAAE vocabulary reference (Indonesian or English source -> preferred AAE rendering). "
            "Use these renderings consistently when they fit the line; this is a reference, not a "
            "word-for-word dictionary, so never force an entry when it would change the meaning or "
            "sound unnatural:\n" + rows
        )
    return "".join(parts)


def style_prompt(style: str | None) -> str:
    """Prompt block for a style setting; empty string when no style is active."""
    key = canonical_style(style)
    if not key:
        return ""
    preset = STYLE_PRESETS.get(key)
    if preset is not None:
        return _preset_block(preset)
    return (
        "\n\nSpeaking style (active for every line; it overrides the rule about lines that are "
        "already in the target language):\n"
        f"Render the translation in this style: {key}.\n"
        "- Keep the meaning, tone and facts of the source line exactly; do not add content that is not in the source.\n"
        "- Do not alter names, numbers, placeholders or markup. When the style would hurt clarity, "
        "choose the lighter form."
    )
