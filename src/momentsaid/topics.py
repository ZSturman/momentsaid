"""Topic taxonomy, archive-wide lexicon tagging, and rule-based commute/activity observations.

The lexicon layer is deterministic and covers every transcript. It favors precision: a topic is tagged
only from specific terms, so broad everyday subjects (family, food, work) are left to the model layer.
"""
from hashlib import sha256
import json
import re

from .db import mark
from .temporal import resolve

RULES_REVISION = "rules-v4"

# id: (label, family, lexicon pattern or None, lexicon confidence)
TAXONOMY = {
    "quantum_physics": ("Quantum physics", "science", r"quantum (?:mechanics|physics|field|theory|biology|computing|computers?|entanglement|level|realm|world)|wave ?functions?|superposition|entanglement|many[- ]worlds|schr[oö]dinger|double[- ]slit|uncertainty principle|heisenberg", 0.9),
    "physics_cosmology": ("Physics and cosmology", "science", r"big bang|black holes?|general relativity|special relativity|theory of relativity|dark matter|dark energy|cosmolog\w+|string theory|space[- ]?time|speed of light|entropy|thermodynamics|particle physics|physicists?", 0.85),
    "space_astronomy": ("Space and astronomy", "science", r"nasa|astronauts?|spacex|telescopes?|galax(?:y|ies)|nebula\w*|exoplanets?|james webb|solar system|the planets|mars rover|moon landing|astronom\w+|asteroids?|comets?", 0.85),
    "biology_evolution": ("Biology and evolution", "science", r"evolution(?:ary)?|natural selection|darwin\w*|\bdna\b|genetic\w*|genomes?|neanderthals?|primates?|homo sapiens|microbes?|bacteria|cells? divid\w+", 0.8),
    "science_general": ("Science (general)", "science", r"scientific method|scientists?|peer[- ]review\w*|scientific", 0.7),
    "consciousness_mind": ("Consciousness and mind", "philosophy", r"consciousness|qualia|sentien\w+|the hard problem|self[- ]awareness|other minds", 0.85),
    "free_will": ("Free will", "philosophy", r"free will|determinism|deterministic|determinists?|compatibilis\w+|sapolsky", 0.95),
    "philosophy": ("Philosophy", "philosophy", r"philosoph\w+|stoic\w*|nietzsche|socrates|plato|aristotle|\bkant\b|existentialis\w+|nihilis\w+|epistemolog\w+|metaphysic\w+|utilitarian\w*|descartes|camus|sartre|objectivism|ayn rand", 0.9),
    "ethics_morality": ("Ethics and morality", "philosophy", r"morality|moral(?:ly)? (?:wrong|right|obligation|code|compass)|ethics|ethical(?:ly)?|immoral", 0.8),
    "religion_christianity": ("Christianity", "religion", r"christian(?:ity|s)?|the bible|biblical|jesus|gospels?|catholic\w*|protestant\w*|baptist|evangelical\w*|scripture|the church|go(?:ing)? to church|pastor|sermon|old testament|new testament|book of genesis|crucifi\w+", 0.9),
    "religion_general": ("Religion and spirituality", "religion", r"religio(?:n|ns|us)|atheis\w+|agnostic\w*|islam\w*|muslims?|buddhis\w+|hindu\w*|judaism|mormon\w*|theolog\w+|spirituality|afterlife|\bthe quran\b", 0.85),
    "world_history": ("World history", "history", r"world war (?:one|two|1|2|i{1,2})|ww(?:1|2|i{1,2})\b|(?:first|second) world war|ancient (?:rome|romans|egypt\w*|greece|greeks|china|history|civilizations?)|roman empire|the romans|byzantin\w+|ottoman\w*|french revolution|cold war|industrial revolution|genghis khan|mongol (?:empire|horde)|napoleon\w*|the renaissance|medieval|middle ages|vikings?|aztecs?|the mayans?|incas?|pharaohs?|spartans?|alexander the great|julius caesar|hitler|nazis?|holocaust|soviet union|stalin|crusades?|samurai|colonialism|bronze age|iron age|mesopotamia\w*|babylon\w*|persian empire|british empire|civil war|american revolution|revolutionary war|founding fathers|constantinople|the plague|black death|hunter[- ]gatherers?|stone age", 0.9),
    "history_general": ("History (general)", "history", r"histor(?:y|ical|ian|ians|ically)\b|history channel", 0.6),
    "politics": ("Politics and government", "society", r"politic\w*|elections?|\bvot(?:e|ed|ing)\b|trump|biden|kamala|democrats?|republicans?|congress|the senate|presiden(?:t|tial) (?:trump|biden|obama|harris|election|race)|liberals?|conservatives?|socialis\w+|capitalis\w+|communis\w+|government", 0.75),
    "economics_finance": ("Economics and money", "society", r"economy|economics|inflation|stock market|stocks|investing|investments?|crypto\w*|bitcoin|interest rates?|recession|taxes|401 ?k|retirement account|mortgage rates?", 0.8),
    "ai_technology": ("Artificial intelligence", "technology", r"artificial intelligence|\bai\b|\ba\.i\.|chat ?gpt|openai|gpt[- ]?\d|large language models?|\bllms?\b|machine learning|neural net\w*|claude|copilot|midjourney|stable diffusion|chatbots?|codex", 0.85),
    "programming_software": ("Programming and software", "technology", r"programm(?:ing|ers?)|coding|\bcoder|python|javascript|typescript|html|\bcss\b|react native|\breact\b|software|developers?|github|databases?|\bsql\b|xcode|swift ?ui|web development|front[- ]end|back[- ]end|full[- ]stack|algorithms?|\bapis?\b|debugg\w+|\bapps?\b(?= (?:i|that|for|to|is|was))", 0.8),
    "film_video": ("Filmmaking and video", "creative", r"film ?mak\w+|filmmakers?|cinematograph\w+|short films?|film festival|screenplay|screenwrit\w+|premiere pro|after effects|davinci|video editing|editing (?:the|my|a) (?:video|film)|shoot(?:ing)? (?:a|the) (?:video|film|scene)|lighting (?:class|setup|kit)|film school|storyboard\w*", 0.85),
    "writing_storytelling": ("Writing and storytelling", "creative", r"storytelling|short stor(?:y|ies)|writing (?:a|my|the) (?:book|story|novel|script)|novels?|plot (?:twist|line|point)|character arcs?|narrative|fiction|story ?boards?|my story|your story|the story", 0.7),
    "art_drawing_animation": ("Art, drawing and animation", "creative", r"drawing|sketch\w*|illustrat\w+|animat(?:ion|ions|ed|ing|or)|blender|3d model\w*|painting|comic(?: book)?s?|coloring book|procreate|artwork", 0.8),
    "music": ("Music", "creative", r"music|songs?|albums?|\bband\b|guitar|piano|concerts?|singing|spotify|playlists?", 0.75),
    "games_gaming": ("Games", "leisure", r"video ?games?|gaming|gamers?|playstation|xbox|nintendo|steam deck|minecraft|zelda|elden ring|dungeons (?:and|&) dragons|\bd&d\b|board games?|chess", 0.85),
    "media_tv_film": ("TV, movies and online media", "leisure", r"netflix|tv shows?|anime|youtube|podcasts?|documentar(?:y|ies)|\bhbo\b|marvel|star wars|lord of the rings|episodes?|movies?", 0.7),
    "books_reading": ("Books and reading", "leisure", r"\bbooks?\b|audiobooks?|reading (?:a|the|this) book|authors?|kindle", 0.75),
    "job_search": ("Job search", "work", r"job interviews?|interview(?:ed|ing)? (?:for|with|at)|résumé|resume\b(?! (?:the|my|work))|applied (?:for|to)|job applications?|job (?:hunt\w*|search\w*|offers?)|linkedin|recruiters?|hiring manager|cover letter", 0.85),
    "casino_gambling": ("Casinos and gambling", "work", r"casinos?|craps|blackjack|poker|roulette|dealers?|pit boss|gambl\w+|slot machines?", 0.85),
    "real_estate_housing": ("Real estate and housing", "work", r"real estate|realtors?|property management|property manager|landlords?|tenants?|four ?plex|duplex|escrow|real estate (?:license|exam)|brokerage|rental propert\w+|house hunting|closing on (?:the|a) (?:house|property)", 0.85),
    "tools_machining": ("Tools and machining", "work", r"sharpen\w*|grind(?:er|ers|ing)|knife grinder|blades?|machin(?:ist|ing)|lathe|weld\w*|planer", 0.8),
    "business_entrepreneurship": ("Business and entrepreneurship", "work", r"start[- ]?ups?|entrepreneur\w*|business plan|small business|my business|our business|customers?|revenue|profit\w*|investors?|\bllc\b", 0.75),
    "education_school": ("School and education", "work", r"college|universit(?:y|ies)|professors?|degrees?|tuition|bootcamp|trade school|graduat\w+|semester|homework|high school|classroom", 0.8),
    "health_medical": ("Health and medicine", "health", r"doctors?|hospital\w*|surger(?:y|ies)|covid|vaccin\w+|diagnos\w+|injur(?:y|ies|ed)|dentist|cancer|disease|medication|prescription|emergency room|physical therapy", 0.8),
    "mental_health": ("Mental health and psychology", "health", r"anxiety|depress\w+|therap(?:y|ist)|mental health|panic attacks?|adhd|psycholog\w+|neuroscien\w+|dopamine|serotonin", 0.8),
    "fitness_exercise": ("Fitness and exercise", "health", r"\bgym\b|work(?:ing)? ?out|exercis\w+|lifting weights|running(?! theory| joke| list| total)|jogging|yoga|push[- ]?ups|calories|weight loss|lost weight", 0.75),
    "travel": ("Travel", "life", r"travel\w*|vacation|flights?|airports?|airbnb|road trip|abroad|passport|\bvisa\b|tourists?|hostel|working holiday", 0.8),
    "nature_outdoors": ("Nature and outdoors", "life", r"hiking|hike|camping|national park|wilderness|glaciers?|trailhead|the mountains|the woods|wildlife", 0.75),
    "hunting_fishing": ("Hunting and fishing", "life", r"hunting|hunt(?:ed|er|ers)?\b|fishing|muskox|moose|caribou|rifle|salmon|halibut", 0.8),
    "pets_animals": ("Pets and animals", "life", r"(?<!hot )\bdogs?\b|pupp(?:y|ies)|\bcats?\b|kittens?|\bpets?\b|veterinarian|\bvet\b", 0.75),
    "parenting_children": ("Children and parenting", "life", r"parenting|pregnan\w+|fatherhood|motherhood|toddlers?|having (?:kids|children|a baby)|be a (?:father|dad|mother|mom)", 0.8),
    "sports": ("Sports", "leisure", r"football|basketball|baseball|soccer|hockey|\bnfl\b|\bnba\b|super bowl|tennis|\bgolf\b|\bufc\b|boxing|olympics", 0.8),
    "language_linguistics": ("Language and linguistics", "society", r"linguistic\w*|grammar|vocabulary|accents?|translat\w+|learn(?:ing)? (?:a |the )?(?:language|japanese|spanish|french|german)", 0.8),
    "social_media_internet": ("Social media and the internet", "technology", r"social media|facebook|instagram|tiktok|twitter|reddit|influencers?|youtubers?", 0.8),
    "aliens_ufos": ("Aliens and UFOs", "science", r"aliens?\b|ufos?\b|extraterrestrial\w*|\buaps?\b", 0.8),
    "holidays_celebrations": ("Holidays and celebrations", "life", r"christmas|thanksgiving|birthday|halloween|new year'?s|easter|anniversary", 0.85),
    "weather": ("Weather", "life", r"weather|snow(?:ing|ed|storm)?|rain(?:ing|ed|y)?\b|thunderstorm|heat ?wave|freezing|blizzard", 0.7),
    "vehicles_driving": ("Vehicles and driving", "life", r"driving|traffic|highway|my car|my truck|the car|commut\w+|gas station|oil change|mechanic|tires?", 0.7),
    "home_diy": ("Building, repair and crafts", "life", r"woodwork\w*|workshop|3d print\w*|drill press|drill(?:ed|ing)? (?:a |the |some )?holes?|power tools?|renovat\w+|remodel\w*|build(?:ing)? (?:a|the|my) (?:shed|table|house|desk)|garden\w*", 0.75),
    "family": ("Family", "relationships", None, 0.0),
    "romantic_relationships": ("Romantic relationships", "relationships", None, 0.0),
    "friendship": ("Friendship", "relationships", None, 0.0),
    "work_career": ("Work and career", "work", None, 0.0),
    "food_cooking": ("Food and cooking", "life", None, 0.0),
    "housing_moving": ("Housing and moving", "life", None, 0.0),
    "emotions_wellbeing": ("Emotions and wellbeing", "health", None, 0.0),
    "daily_life": ("Daily life and logistics", "life", None, 0.0),
    "media_projects": ("Personal creative projects", "creative", None, 0.0),
    "other": ("Other", "other", None, 0.0),
}
TOPIC_IDS = list(TAXONOMY)
PATTERNS = {key: re.compile(r"\b(?:" + pattern + r")\b", re.I)
            for key, (_, _, pattern, _) in TAXONOMY.items() if pattern}

# Query vocabulary: phrases people use in questions, mapped to topic ids.
QUERY_TERMS = {
    "quantum": "quantum_physics", "quantum mechanics": "quantum_physics", "quantum physics": "quantum_physics",
    "free will": "free_will", "determinism": "free_will",
    "christianity": "religion_christianity", "christian": "religion_christianity", "bible": "religion_christianity",
    "jesus": "religion_christianity", "church": "religion_christianity",
    "religion": "religion_general", "god": "religion_general", "atheism": "religion_general",
    "world history": "world_history", "history": "history_general",
    "philosophy": "philosophy", "ethics": "ethics_morality", "morality": "ethics_morality",
    "consciousness": "consciousness_mind", "evolution": "biology_evolution", "biology": "biology_evolution",
    "cosmology": "physics_cosmology", "physics": "physics_cosmology", "space": "space_astronomy",
    "astronomy": "space_astronomy", "politics": "politics", "economy": "economics_finance",
    "money": "economics_finance", "ai": "ai_technology", "artificial intelligence": "ai_technology",
    "programming": "programming_software", "coding": "programming_software", "software": "programming_software",
    "film": "film_video", "filmmaking": "film_video", "video": "film_video", "movies": "media_tv_film",
    "anime": "media_tv_film", "writing": "writing_storytelling", "stories": "writing_storytelling",
    "storytelling": "writing_storytelling", "art": "art_drawing_animation", "drawing": "art_drawing_animation",
    "animation": "art_drawing_animation", "music": "music", "games": "games_gaming", "gaming": "games_gaming",
    "books": "books_reading", "reading": "books_reading", "job search": "job_search", "jobs": "job_search",
    "casino": "casino_gambling", "gambling": "casino_gambling", "real estate": "real_estate_housing",
    "sharpening": "tools_machining", "knives": "tools_machining", "business": "business_entrepreneurship",
    "school": "education_school", "college": "education_school", "education": "education_school",
    "health": "health_medical", "mental health": "mental_health", "psychology": "mental_health",
    "fitness": "fitness_exercise", "exercise": "fitness_exercise", "travel": "travel", "hiking": "nature_outdoors",
    "nature": "nature_outdoors", "hunting": "hunting_fishing", "fishing": "hunting_fishing",
    "pets": "pets_animals", "dogs": "pets_animals", "children": "parenting_children", "kids": "parenting_children",
    "sports": "sports", "language": "language_linguistics", "social media": "social_media_internet",
    "aliens": "aliens_ufos", "ufos": "aliens_ufos", "holidays": "holidays_celebrations", "weather": "weather",
    "driving": "vehicles_driving", "cars": "vehicles_driving", "family": "family", "relationships": "romantic_relationships",
    "dating": "romantic_relationships", "government": "politics", "the government": "politics", "election": "politics", "friends": "friendship", "friendship": "friendship", "work": "work_career",
    "career": "work_career", "job": "work_career", "food": "food_cooking", "cooking": "food_cooking", "housing": "housing_moving",
    "moving": "housing_moving", "emotions": "emotions_wellbeing", "feelings": "emotions_wellbeing",
}

# Rule-based activity observations: present-tense first-person statements only. A review of rules-v2 found
# "I'm going to work" mostly meant "going to work on/out" or a schedule, so "going" is not a commute cue.
FIRST = r"\bi(?:'m| am)\s+(?:(?:just|currently|now|still|finally|actually|literally|out)\s+|,?\s*i'm\s+)*"
ACTIVITY_RULES = [
    ("driving_to_work", "self_reported", 0.9, True,
     re.compile(FIRST + r"(?:driving|commuting)\s+(?:in\s*)?(?:to|into)\s+work\b", re.I)),
    ("driving_to_work", "self_reported", 0.85, False,
     re.compile(FIRST + r"(?:headed|heading|on my way|on the way)\s+(?:in\s*)?(?:to|into)\s+work\b", re.I)),
    ("driving_to_work", "possible", 0.6, False,
     re.compile(r"^\W*(?:(?:okay|alright|so|and|well|hey|hi|hello)\W+)*on (?:my|the) way (?:in )?to work\W*$", re.I)),
    ("driving_from_work", "self_reported", 0.85, True,
     re.compile(FIRST + r"(?:driving|headed|heading|on my way|going)\s+home\s+from\s+work\b", re.I)),
    ("driving", "self_reported", 0.8, True,
     re.compile(FIRST + r"(?:driving|in the car|on the road|stuck in traffic)\b", re.I)),
    ("walking", "self_reported", 0.8, False,
     re.compile(FIRST + r"(?:out\s+)?(?:walking|on a walk|taking a walk)\b", re.I)),
    ("cooking", "self_reported", 0.8, False,
     re.compile(FIRST + r"(?:cooking|making (?:dinner|breakfast|lunch))\b", re.I)),
    ("at_work", "self_reported", 0.8, False,
     re.compile(FIRST + r"(?:at work|on (?:my )?break|on my lunch break)\b", re.I)),
]
NOT_CURRENT = re.compile(r"\b(?:if i|whenever|when i(?:'m| am)|every (?:day|time|morning)|usually|tomorrow|"
                         r"next week|used to|would be|i'll be|i will be|gonna be|going to be|pretend|imagine|"
                         r"or driving home|i remember|i'll|i will|i should)\b", re.I)


def ensure_taxonomy(db):
    db.executemany("INSERT OR IGNORE INTO topic(id,label,family) VALUES (?,?,?)",
                   ((key, label, family) for key, (label, family, _, _) in TAXONOMY.items()))


def topics_in(text):
    return [key for key, pattern in PATTERNS.items() if pattern.search(text)]


def query_topics(text):
    lowered = " " + re.sub(r"[^\w\s]", " ", text.casefold()) + " "
    found = []
    for phrase in sorted(QUERY_TERMS, key=len, reverse=True):
        if f" {phrase} " in lowered and QUERY_TERMS[phrase] not in found:
            found.append(QUERY_TERMS[phrase])
            lowered = lowered.replace(f" {phrase} ", " ")
    return found


def ensure_rules_run(db):
    db.execute("""
        INSERT INTO extraction_run(revision,method,config,active) VALUES (?,?,?,1)
        ON CONFLICT(revision) DO NOTHING
    """, (RULES_REVISION, "rules", json.dumps({"lexicon_topics": len(PATTERNS),
                                               "activity_rules": [rule[0] for rule in ACTIVITY_RULES]})))
    db.execute("""
        INSERT INTO settings VALUES('rules_revision',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value
    """, (RULES_REVISION,))


def tag_recording(db, row):
    """Write lexicon topic mentions and present-tense activity observations for one recording."""
    version = row["active_version"]
    segments = db.execute("""
        SELECT id,ordinal,start_ms,end_ms,text FROM segment WHERE version=? AND trim(text)<>'' ORDER BY ordinal
    """, (version,)).fetchall()
    duration = row["duration_ms"]
    previous = None
    mentions = claims = 0
    for s in segments:
        text = s["text"].replace("’", "'").strip()
        if text == previous:
            continue  # Repeated decoder output is evidence of one utterance at most.
        previous = text
        start, end = s["start_ms"], s["end_ms"]
        timed = start is not None and end is not None and 0 <= start < end and (duration is None or end <= duration)
        for topic in topics_in(text):
            matched = PATTERNS[topic].search(text)[0]
            db.execute("""
                INSERT OR IGNORE INTO topic_mention(recording_id,version,topic,first_segment,last_segment,
                    start_ms,end_ms,method,revision,evidence,confidence)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
            """, (row["id"], version, topic, s["id"], s["id"], start if timed else None, end if timed else None,
                  "lexicon", RULES_REVISION, matched, TAXONOMY[topic][3]))
            mentions += 1
        if NOT_CURRENT.search(text):
            continue
        seen = set()
        for activity, modality, confidence, mode_stated, pattern in ACTIVITY_RULES:
            match = pattern.search(text)
            if not match or activity in seen or (activity == "driving" and seen):
                continue
            seen.add(activity)
            key = sha256(f"{version}:{s['id']}:activity:{activity}".encode()).hexdigest()[:24]
            time = resolve("now", "", row["stamp_local"])
            time_id = db.execute("""
                INSERT INTO temporal_extent(relation,earliest,latest,precision,expression,basis) VALUES (?,?,?,?,?,?)
            """, ("now", time["earliest"], time["latest"], time["precision"], match[0], time["basis"])).lastrowid
            subject = row["sender"].split(" ")[0]
            description = {"driving_to_work": "Reports driving to work" if mode_stated
                           else "Reports being on the way to work; travel mode not stated", "driving_from_work": "Reports driving home from work",
                           "driving": "Reports driving", "walking": "Reports walking", "cooking": "Reports cooking",
                           "at_work": "Reports being at work"}[activity]
            if modality == "possible":
                description = "Says 'on my way to work' without a first-person present-tense verb"
            db.execute("""
                INSERT OR IGNORE INTO claim(id,claim_key,recording_id,version,segment_id,revision,kind,category,subject,
                    predicate,object,object_type,activity,modality,description,start_ms,end_ms,event_time,observed_at,
                    confidence,date_confidence,speaker,quote,quote_match,method,explicit,confidence_basis)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (sha256(f"{RULES_REVISION}:{key}".encode()).hexdigest()[:24], key, row["id"], version, s["id"],
                  RULES_REVISION, "activity", activity, subject, "is", activity.replace("_", " "), "activity",
                  activity, "actual" if modality == "self_reported" else "possible", description,
                  start if timed else None, end if timed else None, time_id, row["stamp_local"],
                  confidence if timed else min(confidence, 0.6), time["confidence"], row["sender"], s["text"].strip(),
                  "exact", "rules", 1,
                  json.dumps({"rule": activity, "matched": match[0], "timed": timed, "travel_mode_stated": mode_stated,
                              "present_tense_first_person": modality == "self_reported"})))
            claims += 1
    mark(db, row["id"], "rules", RULES_REVISION, version, detail=json.dumps({"mentions": mentions, "claims": claims}))
    return mentions, claims


def run_rules(db, announce, *, recording_ids=None):
    with db:
        ensure_taxonomy(db)
        ensure_rules_run(db)
    rows = db.execute("""
        SELECT r.* FROM recording r WHERE r.present=1 AND r.active_version IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM stage s WHERE s.recording_id=r.id AND s.name='rules' AND s.revision=?
            AND s.input_key=r.active_version AND s.status='complete')
        ORDER BY r.thread,r.stamp_local
    """, (RULES_REVISION,)).fetchall()
    if recording_ids is not None:
        rows = [row for row in rows if row["id"] in recording_ids]
    totals = [0, 0]
    for i, row in enumerate(rows, 1):
        with db:
            mentions, claims = tag_recording(db, row)
        totals[0] += mentions
        totals[1] += claims
        if i % 500 == 0:
            announce(f"Tagged {i:,}/{len(rows):,} recordings")
    return {"revision": RULES_REVISION, "recordings": len(rows), "topic_mentions": totals[0], "activity_claims": totals[1]}
