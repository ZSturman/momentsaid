"""Archive-wide lexicon facets: every animal named and fine-grained subjects (math, quantum mechanics, ...).

Like the keyword topics, this layer is deterministic and covers every transcript. It is finer than the topic
taxonomy: "math.probability" or "qm.entanglement" rather than "science". Idioms, brands, sports teams and
programming senses are excluded by context patterns, so "sick as a dog" or "Python script" are not animals.
"""
import re

from .db import mark

LEXICON_REVISION = "lexicon-v1"

# family: {canonical: "surface|surface"}; plurals listed explicitly where irregular, regular "s" added below.
ANIMALS = {
    "pets": {"dog": "dog|doggy|doggie|doggo|puppy|puppies|pup|pups", "cat": "cat|kitty|kitten|kittens|kitties",
             "hamster": "hamster", "guinea pig": "guinea pig", "ferret": "ferret", "rabbit": "rabbit|bunny|bunnies",
             "goldfish": "goldfish", "parakeet": "parakeet|budgie"},
    "farm": {"cow": "cow|cattle|calf|calves", "horse": "horse|pony|ponies|foal", "pig": "pig|piglet|hog",
             "goat": "goat", "sheep": "sheep|lamb", "chicken": "chicken|hen|rooster", "donkey": "donkey|mule",
             "llama": "llama|alpaca", "turkey": "turkey", "bull": "bull|ox|oxen"},
    "wild mammals": {"bear": "bear|grizzly|grizzlies|black bear|brown bear|polar bear|cub", "moose": "moose",
                     "muskox": "muskox|musk ox|muskoxen|musk oxen", "deer": "deer|fawn", "elk": "elk",
                     "caribou": "caribou|reindeer", "wolf": "wolf|wolves", "fox": "fox|foxes", "coyote": "coyote",
                     "raccoon": "raccoon", "squirrel": "squirrel", "chipmunk": "chipmunk", "hare": "hare",
                     "beaver": "beaver", "porcupine": "porcupine", "otter": "otter|sea otter", "mink": "mink",
                     "bat": "bats", "mouse": "mouse|mice", "rat": "rat", "skunk": "skunk", "badger": "badger",
                     "bison": "bison|buffalo|buffaloes", "mountain goat": "mountain goat|dall sheep",
                     "lynx": "lynx|bobcat", "cougar": "cougar|mountain lion|puma", "lion": "lion|lioness",
                     "tiger": "tiger", "leopard": "leopard", "cheetah": "cheetah", "elephant": "elephant",
                     "giraffe": "giraffe", "zebra": "zebra", "hippo": "hippo|hippopotamus", "rhino": "rhino|rhinoceros",
                     "gorilla": "gorilla", "chimpanzee": "chimp|chimpanzee|bonobo", "monkey": "monkey|baboon",
                     "orangutan": "orangutan", "ape": "ape", "camel": "camel", "panda": "panda", "sloth": "sloth",
                     "armadillo": "armadillo", "hedgehog": "hedgehog", "mole": "moles", "weasel": "weasel|stoat",
                     "wolverine": "wolverine", "hyena": "hyena", "boar": "boar|wild pig"},
    "australian": {"kangaroo": "kangaroo|roo|roos", "wallaby": "wallaby|wallabies", "koala": "koala",
                   "wombat": "wombat", "possum": "possum|opossum", "platypus": "platypus|platypuses",
                   "echidna": "echidna", "dingo": "dingo", "quokka": "quokka", "tasmanian devil": "tasmanian devil",
                   "cassowary": "cassowary", "kookaburra": "kookaburra", "cockatoo": "cockatoo|galah",
                   "emu": "emu", "ibis": "ibis|bin chicken"},
    "sea life": {"whale": "whale|humpback|orca|killer whale|beluga", "dolphin": "dolphin|porpoise",
                 "seal": "seals|sea lion|walrus|walruses", "shark": "shark", "octopus": "octopus|octopuses|octopi",
                 "squid": "squid", "jellyfish": "jellyfish|jellies", "crab": "crab|king crab", "lobster": "lobster",
                 "shrimp": "shrimp|prawn", "clam": "clam|oyster|mussel|scallop", "starfish": "starfish|sea star",
                 "manatee": "manatee|dugong", "sea turtle": "sea turtle", "stingray": "stingray|manta ray",
                 "coral": "coral reef|corals"},
    "fish": {"salmon": "salmon|king salmon|sockeye|coho|chinook", "halibut": "halibut", "trout": "trout",
             "cod": "cod", "tuna": "tuna", "pike": "pike", "bass": "largemouth bass|bass fishing", "catfish": "catfish",
             "carp": "carp", "fish": "fish|fishes"},
    "birds": {"eagle": "eagle|bald eagle", "raven": "raven", "crow": "crow", "magpie": "magpie",
              "seagull": "seagull|gull", "pigeon": "pigeon|dove", "duck": "ducks|duckling|mallard", "goose": "goose|geese",
              "swan": "swan", "owl": "owl", "hawk": "hawk|falcon|osprey", "parrot": "parrot|macaw",
              "ostrich": "ostrich", "penguin": "penguin", "puffin": "puffin", "hummingbird": "hummingbird",
              "robin": "robin", "sparrow": "sparrow|finch", "ptarmigan": "ptarmigan|grouse", "flamingo": "flamingo",
              "pelican": "pelican", "woodpecker": "woodpecker", "vulture": "vulture|buzzard", "bird": "bird|birdie"},
    "reptiles and amphibians": {"snake": "snake|rattlesnake|cobra|viper|boa|ball python", "lizard": "lizard|gecko|iguana",
                                "crocodile": "crocodile|croc|crocs|alligator|gator", "turtle": "turtle|tortoise",
                                "frog": "frog|toad|tadpole", "salamander": "salamander|newt", "chameleon": "chameleon",
                                "komodo dragon": "komodo dragon"},
    "insects and small creatures": {"bee": "bee|bumblebee|honeybee", "wasp": "wasp|hornet|yellowjacket", "ant": "ant",
                                    "spider": "spider|tarantula", "mosquito": "mosquito|mosquitoes|mozzie",
                                    "butterfly": "butterfly|butterflies|caterpillar", "moth": "moth",
                                    "beetle": "beetle", "cockroach": "cockroach|roach", "termite": "termite",
                                    "tick": "ticks", "flea": "flea", "grasshopper": "grasshopper|locust",
                                    "ladybug": "ladybug|ladybird", "scorpion": "scorpion", "worm": "worm|earthworm",
                                    "snail": "snail|slug", "dragonfly": "dragonfly|dragonflies", "firefly": "firefly|fireflies",
                                    "tardigrade": "tardigrade|water bear"},
    "prehistoric": {"dinosaur": "dinosaur|dino|t-rex|t rex|tyrannosaurus|velociraptor|triceratops|stegosaurus|brontosaurus",
                    "mammoth": "mammoth|woolly mammoth|mastodon", "saber-toothed cat": "saber-tooth|sabertooth|saber-toothed",
                    "trilobite": "trilobite"},
    "mythical": {"dragon": "dragon", "unicorn": "unicorn", "bigfoot": "bigfoot|sasquatch|yeti",
                 "mermaid": "mermaid", "griffin": "griffin|gryphon", "phoenix": "phoenix bird"},
    "general": {"animal": "animal|critter|creature|wildlife", "pet": "pet|pets"},
}
# A match inside one of these phrases is not an animal mention.
IDIOMS = [
    "sick as a dog", "dog days", "hot ?dogs?", "corn ?dogs?", "dog[- ]eared", "dog tired", "top dog", "dog[- ]eat[- ]dog",
    "work(?:ing)? like a dog", "cat'?s out of the bag", "cat got your tongue", "curiosity killed the cat",
    "elephant in the room", "chicken(?:ed)? out", "fried chicken", "chicken scratch", "cold turkey",
    "chicken (?:sandwich\\w*|breasts?|wings?|nuggets?|salads?|soup|tenders?|strips?|curry|thighs?|parm\\w*|burgers?|wraps?|"
    "pot ?pie|noodle|fried rice|alfredo|tikka|teriyaki|and (?:rice|waffles))", "turkey (?:sandwich\\w*|bacon|burgers?|club)",
    "holy cow", "cash cow", "have a cow", "dark horse", "horse ?power", "hold your horses", "high horse",
    "horse(?:ing)? around", "pig ?out", "guinea pig for", "bull ?(?:market|run|shit|crap)", "red bull",
    "bear (?:market|in mind|with me)", "bears? with", "can'?t bear", "goose ?bumps", "wild goose chase", "bee ?line",
    "busy bee", "bee'?s knees", "can of worms", "rat race", "monkey (?:wrench|business|bars)", "copy ?cat",
    "cat ?fish(?:ed|ing)", "fox news", "firefox", "seal (?:the deal|it|of approval)", "navy seals?", "spider[- ]?man",
    "bat ?man", "baseball bats?", "(?:computer|wireless|gaming) mouse", "mouse (?:click|pad|button|cursor|over)",
    "click the mouse", "python (?:script|code|library|librar(?:y|ies)|programming|developer|class|course|tutorial|"
    "project|file|package|function)", "(?:in|learn(?:ing)?|using|write|wrote|writing) python", "jaguar (?:car|xj|f-type)",
    "ford mustang", "eagles? (?:game|fans?|won|lost)", "(?:seattle )?seahawks", "chicago bears", "the bears game",
    "lions game", "detroit lions", "tigers? (?:game|woods)", "tiger king", "bulls game", "dolphins game", "the ducks",
    "ducks game", "duck (?:down|under|out|tape)", "ugly duckling", "sitting duck", "lame duck", "early bird",
    "bird'?s[- ]eye", "birds of a feather", "kill two birds", "a little bird told", "the birds? and the bees",
    "shark tank", "loan shark", "card shark", "snake oil", "snake eyes", "crocs? (?:shoes|sandals)", "my crocs",
    "wearing crocs", "lone wolf", "cry(?:ing)? wolf", "wolf (?:down|of wall street)", "social butterfly",
    "butterflies in my stomach", "butterfly effect", "frog in (?:my|your|the) throat", "fly on the wall",
    "fish out of water", "bigger fish to fry", "fishy", "crocodile tears", "dino nuggets?", "dragon ball",
    "house of the dragon", "how to train your dragon", "dragon'?s den", "dungeons (?:and|&) dragons", "pet peeves?",
    "pet projects?", "teacher'?s pet", "party animal", "quantum leap",
]
ANIMAL_EXCLUSIONS = re.compile(r"\b(?:" + "|".join(IDIOMS) + r")\b", re.I)
# Senses that are animals only with a nearby animal word.
NEEDS_CONTEXT = {"bats", "mouse", "mice", "moles", "seals", "ticks", "ducks", "crow", "crows", "robin", "pike", "cod",
                 "turkey", "turkeys", "fish", "bull", "bulls", "buck", "bucks", "doe", "cub", "cubs", "sparrow", "hare",
                 "mole", "seal", "tick", "duck", "roo", "roos", "croc", "crocs", "dove", "boa", "viper", "phoenix bird"}
ANIMAL_CONTEXT = re.compile(r"\b(?:animal|wild|wildlife|pet|zoo|bird|fur|tail|nest|hunt\w*|fish(?:ing|ed)?|caught|"
                            r"catch|bite|bit|trap\w*|feed\w*|cage|species|eat(?:s|ing)? (?:the|a)|swim\w*|fly(?:ing)?|"
                            r"poo|chirp\w*|squeak\w*|outside|backyard|yard|woods|forest|ocean|river|lake|creek|"
                            r"tank|aquarium|ears|paws?|hatch\w*|eggs?|roadkill|ran across|killed|dead)\b", re.I)


def _forms(surfaces):
    forms = set()
    for surface in surfaces.split("|"):
        forms.add(surface)
        if not surface.endswith("s"):
            forms.add(surface + ("es" if surface.endswith(("x", "ch", "sh")) else "s"))
    return forms


ANIMAL_INDEX = {}
for _family, _members in ANIMALS.items():
    for _canonical, _surfaces in _members.items():
        for _form in _forms(_surfaces):
            ANIMAL_INDEX.setdefault(_form, (_canonical, _family))
ANIMAL_PATTERN = re.compile(r"\b(?:" + "|".join(re.escape(f).replace(r"\ ", r"[\s-]+") for f in
                                                sorted(ANIMAL_INDEX, key=len, reverse=True)) + r")\b(?!-man)", re.I)
ANIMAL_FAMILY = {canonical: family for family, members in ANIMALS.items() for canonical in members}

# id: (label, area, pattern). Areas group subjects in the explorer.
SUBJECTS = {
    # Mathematics
    "math.general": ("Mathematics (general)", "Mathematics", r"math|maths|mathematics|mathematical\w*|mathematician\w*"),
    "math.arithmetic": ("Arithmetic and numbers", "Mathematics", r"multiplication|multiply(?:ing)?|division|long division|fractions?|decimals?|percentages?|times tables?|arithmetic|square roots?|exponents?"),
    "math.algebra": ("Algebra and equations", "Mathematics", r"algebra\w*|equations?|variables? (?:x|y)|solve for x|quadratic|polynomials?|linear equations?"),
    "math.geometry": ("Geometry and shapes", "Mathematics", r"geometry|geometric\w*|triangles?|pythagoras|pythagorean|hypotenuse|circumference|radius|diameter|polygons?|hexagons?|angles? (?:of|add)|euclid\w*|tessellat\w+"),
    "math.trigonometry": ("Trigonometry", "Mathematics", r"trigonometry|sine|cosine|tangent of|sin\(|cos\("),
    "math.calculus": ("Calculus", "Mathematics", r"calculus|derivatives?|integrals?|differentiat\w+|limits? (?:of|as)|rate of change|newton'?s method|leibniz"),
    "math.probability": ("Probability and statistics", "Mathematics", r"probabilit\w+|statistic\w*|odds of|monty hall|bell curve|standard deviation|averages? (?:out|of)|law of large numbers|bayes\w*|expected value|random(?:ness| chance)|house edge|regression to the mean|sample size|correlation|percentile"),
    "math.infinity": ("Infinity", "Mathematics", r"infinit\w+|cantor|hilbert'?s hotel|countabl\w+|uncountabl\w+|asymptot\w+"),
    "math.primes": ("Prime numbers and number theory", "Mathematics", r"prime numbers?|primes|number theory|riemann|divisib\w+|integers?|even numbers?|odd numbers?|perfect numbers?|collatz"),
    "math.constants": ("Pi, e and special numbers", "Mathematics", r"\bpi\b|3\.14|euler'?s (?:number|identity)|golden ratio|fibonacci|phi\b|irrational numbers?|imaginary numbers?|complex numbers?|square root of (?:two|2|negative)"),
    "math.exponential": ("Exponentials and logarithms", "Mathematics", r"exponential\w*|logarithm\w*|\blogs? base|compound(?:ing)? interest|doubling (?:time|every)|power laws?|orders? of magnitude"),
    "math.dimensions": ("Dimensions and higher geometry", "Mathematics", r"(?:fourth|4th|fifth|higher|extra|four|five|eleven|11|ten|10) dimension\w*|tesseract|hypercube|n-dimensional|flatland|dimensional\w*"),
    "math.topology": ("Topology, fractals and chaos", "Mathematics", r"topolog\w+|m[oö]bius|klein bottle|fractals?|mandelbrot|chaos theory|strange attractor|butterfly effect|self-similar\w*"),
    "math.logic": ("Logic, proofs and paradoxes", "Mathematics", r"mathematical proofs?|proof by|theorems?|axioms?|g[oö]del|incompleteness|paradox\w*|syllogism|boolean|logical fallac\w+|set theory|russell'?s paradox|zeno"),
    "math.game_theory": ("Game theory and decision math", "Mathematics", r"game theory|prisoner'?s dilemma|nash equilibrium|zero[- ]sum|tragedy of the commons|optimal strategy"),
    "math.computation": ("Algorithms and computation", "Mathematics", r"algorithms?|turing machine|halting problem|big o notation|binary (?:code|numbers?)|computational\w*|p (?:vs|versus) np|encryption|cryptograph\w+"),
    "math.matrices": ("Vectors and matrices", "Mathematics", r"matri(?:x|ces)|vectors?|linear algebra|eigen\w+|tensors?|dot product|cross product"),
    # Quantum mechanics
    "qm.general": ("Quantum mechanics (general)", "Quantum mechanics", r"quantum (?:mechanics|physics|theory|world|level|realm|scale|stuff)|quantum"),
    "qm.superposition": ("Superposition", "Quantum mechanics", r"superposition\w*|two places at once|both states"),
    "qm.entanglement": ("Entanglement", "Quantum mechanics", r"entangle\w+|spooky action|bell'?s (?:theorem|inequality)|epr paradox|nonlocal\w*"),
    "qm.wavefunction": ("Wave function and collapse", "Quantum mechanics", r"wave ?functions?|collapse of the wave|wave function collapse|wave-particle|particle-wave|wave particle duality|probability waves?|schr[oö]dinger'?s equation"),
    "qm.double_slit": ("Double-slit experiment", "Quantum mechanics", r"double[- ]slit|two[- ]slit|slit experiment|interference pattern"),
    "qm.observer": ("Observer effect and measurement", "Quantum mechanics", r"observer effect|act of (?:observing|observation|measurement)|measurement problem|when you (?:observe|measure) (?:it|them|the)|copenhagen interpretation|decoherence"),
    "qm.uncertainty": ("Uncertainty principle", "Quantum mechanics", r"uncertainty principle|heisenberg"),
    "qm.cat": ("Schrödinger's cat", "Quantum mechanics", r"schr[oö]dinger'?s cat|schr[oö]dinger|schrodinger|shrodinger"),
    "qm.many_worlds": ("Many worlds and multiverse", "Quantum mechanics", r"many[- ]worlds|multiverse|parallel universes?|everett|branching universes?|alternate (?:universes?|realities)"),
    "qm.tunneling": ("Quantum tunneling", "Quantum mechanics", r"quantum tunnel\w*|tunneling effect"),
    "qm.computing": ("Quantum computing", "Quantum mechanics", r"quantum comput\w+|qubits?"),
    "qm.biology": ("Quantum biology", "Quantum mechanics", r"quantum biology|quantum effects? in (?:the brain|biology|birds|photosynthesis)|orch[- ]or|penrose"),
    "qm.field": ("Quantum fields and particles", "Quantum mechanics", r"quantum field\w*|quantum foam|virtual particles?|zero[- ]point energy|vacuum energy|planck\w*|quarks?|bosons?|higgs|fermions?|photons?|electrons?|neutrinos?|standard model"),
    # Physics and cosmology
    "physics.relativity": ("Relativity and spacetime", "Physics and cosmology", r"relativity|space[- ]?time|time dilation|einstein|curvature of space|light cone|twin paradox|frames? of reference|e ?= ?mc|mass[- ]energy"),
    "physics.light": ("Speed of light", "Physics and cosmology", r"speed of light|light[- ]years?|faster than light|light speed|lightspeed|photon"),
    "physics.gravity": ("Gravity", "Physics and cosmology", r"gravity|gravitational\w*|graviton|newton'?s laws?|orbit\w*|free fall|weightless\w*"),
    "physics.entropy": ("Entropy and thermodynamics", "Physics and cosmology", r"entropy|thermodynamic\w*|heat death|arrow of time|second law"),
    "physics.time": ("Time and time travel", "Physics and cosmology", r"time travel\w*|nature of time|block universe|time loops?|grandfather paradox|wormholes?|closed timelike|travel back in time"),
    "physics.black_holes": ("Black holes", "Physics and cosmology", r"black holes?|event horizon|singularit(?:y|ies)|hawking radiation|spaghettif\w+"),
    "physics.big_bang": ("Big Bang and the early universe", "Physics and cosmology", r"big bang|cosmic (?:inflation|microwave)|inflation(?:ary)? (?:theory|universe)|origin of the universe|before the big bang|age of the universe"),
    "physics.dark": ("Dark matter and dark energy", "Physics and cosmology", r"dark matter|dark energy|expansion of the universe|universe is expanding|hubble constant"),
    "physics.strings": ("String theory and unification", "Physics and cosmology", r"string theory|m-theory|theory of everything|unif(?:y|ied) theory|grand unified|loop quantum gravity|quantum gravity"),
    "physics.energy": ("Energy, matter and forces", "Physics and cosmology", r"electromagnet\w*|magnetic fields?|nuclear (?:fusion|fission|power|energy)|fusion reactor|antimatter|atoms?|atomic|particle accelerator|large hadron|cern|kinetic energy|potential energy|conservation of energy|perpetual motion"),
    "physics.cosmos": ("Stars, galaxies and the cosmos", "Physics and cosmology", r"galax(?:y|ies)|milky way|andromeda|nebula\w*|supernova\w*|neutron stars?|pulsars?|quasars?|stars? (?:form|die|explode)|observable universe|size of the universe|cosmos|cosmolog\w+"),
    "space.solar": ("Solar system and exploration", "Physics and cosmology", r"solar system|mars|jupiter|saturn|venus|mercury|neptune|uranus|pluto|the moon|moon landing|asteroids?|comets?|nasa|spacex|rockets?|astronauts?|space station|james webb|telescopes?|exoplanets?"),
    "space.aliens": ("Alien life and the Fermi paradox", "Physics and cosmology", r"aliens?|extraterrestrial\w*|fermi paradox|great filter|drake equation|ufos?|uaps?|seti|life on other planets|intelligent life"),
    "physics.simulation": ("Simulation hypothesis", "Physics and cosmology", r"simulation (?:theory|hypothesis|argument)|living in a simulation|we'?re in a simulation|simulated (?:universe|reality)|bostrom"),
    # Mind, life and philosophy
    "mind.consciousness": ("Consciousness", "Mind and philosophy", r"consciousness|conscious experience|qualia|hard problem|sentien\w+|self[- ]aware\w*|panpsychism"),
    "mind.free_will": ("Free will and determinism", "Mind and philosophy", r"free will|determinis\w+|compatibilis\w+|sapolsky|libertarian free will"),
    "mind.brain": ("Brain and neuroscience", "Mind and philosophy", r"neuroscien\w+|neurons?|neural|brain chemistry|dopamine|serotonin|cortex|prefrontal|amygdala|hippocampus|neuroplasticity|synapses?"),
    "mind.memory": ("Memory and perception", "Mind and philosophy", r"false memor\w+|how memory works|perception|optical illusions?|placebo|cognitive bias\w*|confirmation bias|dunning[- ]kruger"),
    "mind.ai": ("AI, minds and machines", "Mind and philosophy", r"ai (?:consciousness|sentience|alignment|safety|risk)|artificial general intelligence|\bagi\b|superintelligen\w+|technological singularity|turing test|chinese room|chatgpt|large language models?|llms?|neural networks?"),
    "philosophy.meaning": ("Meaning of life and existentialism", "Mind and philosophy", r"meaning of life|purpose of life|existential\w*|nihilis\w+|absurdis\w+|camus|sartre|nietzsche|meaningless\w*"),
    "philosophy.ethics": ("Ethics and morality", "Mind and philosophy", r"ethic\w*|moralit\w+|moral (?:philosophy|realism|relativism)|utilitarian\w*|trolley problem|kant\w*|virtue ethics|categorical imperative"),
    "philosophy.knowledge": ("Truth, knowledge and belief", "Mind and philosophy", r"epistemolog\w+|solipsis\w+|skepticism|empiricis\w+|occam'?s razor|burden of proof|falsifiab\w+|what is truth|objective truth|brain in a vat"),
    "philosophy.stoicism": ("Stoicism and Eastern philosophy", "Mind and philosophy", r"stoic\w*|marcus aurelius|seneca|epictetus|buddhis\w+|zen|taois\w+|tao te ching|meditation|mindfulness|ego death"),
    "philosophy.identity": ("Personal identity and self", "Mind and philosophy", r"ship of theseus|personal identity|teleport\w*|sense of self|no[- ]self|mind uploading|upload (?:my|your|our) (?:brain|mind|consciousness)"),
    # Life sciences
    "bio.evolution": ("Evolution", "Life sciences", r"evolution\w*|natural selection|darwin\w*|survival of the fittest|common ancestor|speciation|mutations?"),
    "bio.genetics": ("Genetics and DNA", "Life sciences", r"\bdna\b|genes?|genetic\w*|genom\w+|crispr|chromosom\w+|epigenetic\w*|heritab\w+"),
    "bio.origins": ("Origin of life and human origins", "Life sciences", r"origin of life|abiogenesis|primordial soup|neanderthal\w*|homo sapiens|early humans|hunter[- ]gatherers?|human evolution"),
    "bio.microbes": ("Cells, microbes and viruses", "Life sciences", r"bacteri\w+|microb\w+|viruses|virus|mitochondria|cells divid\w+|stem cells?|immune system|microbiome"),
    "bio.aging": ("Aging and longevity", "Life sciences", r"aging|anti-aging|longevity|lifespan|immortal\w*|telomeres?|live forever"),
    # Death and mortality (lexicon cue; deaths themselves come from the model pass)
    "life.death": ("Death and mortality", "Life and death", r"died|dying|passed away|death|deaths|funeral|grief|griev\w+|mortality|afterlife|put (?:him|her|it|them) down|put to sleep|euthani\w+|obituar\w+|memorial|r\.?i\.?p\.?|cremat\w+|burial"),
    "life.dreams": ("Dreams and nightmares", "Life and death", r"i had (?:a|this|the (?:weirdest|craziest|strangest)) dream|i dreamt|i dreamed|nightmares?|lucid dream\w*|my dream last night|in my dream"),
    "life.birth": ("Pregnancy and birth", "Life and death", r"pregnan\w+|gave birth|giving birth|newborn|baby is (?:due|coming)|due date|ultrasound|midwife|maternity"),
    # Creative forms
    "creative.screenplay": ("Screenplays and scripts", "Creative work", r"screenplays?|scripts?|screenwrit\w+|scene (?:where|in which)|act (?:one|two|three)|storyboard\w*|pilot episode|treatment for"),
    "creative.story": ("Stories, plots and characters", "Creative work", r"story ideas?|storyline|plot (?:twist|of)|the plot|main character|protagonist|antagonist|villain|world[- ]?building|backstory|character arc|narrative|short story|novel"),
    "creative.comic": ("Comics and illustration", "Creative work", r"comics?|graphic novel|illustrat\w+|doodl\w+|panels?|inking|sketchbook|coloring book"),
    "creative.animation": ("Animation and 3D", "Creative work", r"animat\w+|blender|3d model\w*|rigging|keyframe\w*|render\w*|cinema 4d"),
    "creative.game_design": ("Game design", "Creative work", r"game design|game idea|board game|card game|video game idea|game mechanic\w*|level design|unity engine|unreal engine|godot"),
    "creative.music": ("Songs and music making", "Creative work", r"wrote a song|writing a song|lyrics|melody|chord\w*|guitar|piano|ukulele|drums|beatbox\w*|garageband|logic pro"),
    "creative.invention": ("Inventions and app ideas", "Creative work", r"app idea|an idea for an? app|business idea|invent(?:ed|ion|ions|ing|or|ors|s)?|patent(?:ed|s)?|prototype\w*|startup|side project|minimum viable|mvp"),
    "creative.photography": ("Photography and film craft", "Creative work", r"photograph\w*|cinematograph\w*|lighting setup|lens|lenses|aperture|shutter speed|depth of field|color grad\w+|editing software|premiere pro|final cut|davinci"),
    # History and society
    "history.ancient": ("Ancient history", "History and society", r"ancient (?:egypt|rome|greece|history|civilizations?)|romans?|roman empire|pharaohs?|pyramids?|mesopotamia|sumer\w*|aztecs?|mayans?|incas?|vikings?|spartans?|byzantin\w+"),
    "history.modern": ("World wars and modern history", "History and society", r"world war (?:one|two|i|ii|1|2)|ww(?:1|2|i|ii)|nazis?|hitler|holocaust|cold war|soviet\w*|vietnam war|civil war|industrial revolution|great depression|cuban missile"),
    "society.religion": ("Religion, God and scripture", "History and society", r"\bgod\b|jesus|bible|biblical|scripture|christian\w*|church|atheis\w+|agnostic\w*|prayer|pray\w*|heaven|hell\b|satan|genesis|resurrection|islam|muslim|hindu\w*|mormon\w*"),
    "society.politics": ("Politics and government", "History and society", r"politic\w*|government|democra\w+|republican\w*|election\w*|congress|senate|president|trump|biden|harris|liberal\w*|conservative\w*|socialis\w+|capitalis\w+|communis\w+|libertarian\w*"),
    "society.economics": ("Economics and money systems", "History and society", r"econom\w+|inflation|recession|interest rates?|stock market|crypto\w*|bitcoin|universal basic income|\bubi\b|minimum wage|supply and demand|federal reserve|taxes|tax rates?"),
}
SUBJECT_PATTERNS = {key: re.compile(r"\b(?:" + pattern + r")\b", re.I) for key, (_, _, pattern) in SUBJECTS.items()}
# Words that look like subjects but are almost always everyday speech in this archive.
SUBJECT_EXCLUSIONS = {
    "math.algebra": re.compile(r"\bvariables?\b(?! (?:x|y))", re.I),
    "math.logic": re.compile(r"\bproof of (?:purchase|address|insurance|income)|proofread\w*|waterproof|bulletproof|fireproof", re.I),
    "space.solar": re.compile(r"\bmercury (?:poisoning|levels)|over the moon|once in a blue moon|mars bar|freddie mercury", re.I),
    "math.computation": re.compile(r"\bthe (?:\w+ )?algorithms?\b|(?:youtube|tiktok|instagram|facebook|social media|their) algorithms?", re.I),
    "math.matrices": re.compile(r"\bthe matrix\b|matrix (?:movies?|reloaded|resurrections)", re.I),
    "physics.gravity": re.compile(r"\bgravity (?:falls|of the situation)\b", re.I),
    "philosophy.ethics": re.compile(r"\bwork ethics?\b", re.I),
    "creative.screenplay": re.compile(r"\b(?:python|shell|bash|a little|automation|apple|my|the) scripts?\b(?=.{0,40}(?:code|run|python|automat))|scripting", re.I),
    "creative.comic": re.compile(r"\bsolar panels?|panel(?:s)? (?:discussion|of experts)|comic ?con|illustrat(?:e|es|ed|ing) (?:my|the|this|that) point|to illustrate", re.I),
    "qm.general": re.compile(r"\bquantum leap\b", re.I),
    "society.religion": re.compile(r"\boh my god|oh god|thank god|god ?damn|god knows|for god'?s sake|god forbid|swear to god|jesus christ\W*$|hell of a|hell yeah|what the hell|the hell|heck|go to hell", re.I),
    "life.death": re.compile(r"\bdeath valley|death star|scared to death|bored to death|to death\b|dying to\b|dying of laughter|i'?m dying\b|deadline|dead (?:tired|serious|set|end|battery)|death metal", re.I),
}


def canonical_animal(name):
    """The lexicon's species for a free-text animal name ("musk ox" -> "muskox"), or the name itself."""
    if not name:
        return None
    key = " ".join(re.split(r"[\s-]+", name.casefold().strip()))
    found = ANIMAL_INDEX.get(key) or ANIMAL_INDEX.get(key.replace(" ", "")) or ANIMAL_INDEX.get(key.replace(" ", "-"))
    if not found and " " in key:
        found = ANIMAL_INDEX.get(key.split(" ")[-1])  # "golden retriever" stays itself, "black bear" -> bear
    return found[0] if found else key


def animals_in(text):
    """Animal mentions in a line as (canonical, family, surface)."""
    if not ANIMAL_PATTERN.search(text):
        return []
    masked = ANIMAL_EXCLUSIONS.sub(lambda m: " " * len(m[0]), text)
    found, seen = [], set()
    for match in ANIMAL_PATTERN.finditer(masked):
        surface = " ".join(re.split(r"[\s-]+", match[0].casefold()))
        canonical, family = ANIMAL_INDEX.get(surface) or ANIMAL_INDEX.get(surface.replace(" ", "-")) or (None, None)
        if not canonical:
            continue
        if surface in NEEDS_CONTEXT and not ANIMAL_CONTEXT.search(
                masked[:match.start()] + masked[match.end():]):
            continue
        if canonical not in seen:
            seen.add(canonical)
            found.append((canonical, family, match[0]))
    return found


def subjects_in(text):
    found = []
    for key, pattern in SUBJECT_PATTERNS.items():
        match = pattern.search(text)
        if not match:
            continue
        exclusion = SUBJECT_EXCLUSIONS.get(key)
        if exclusion:
            masked = exclusion.sub(lambda m: " " * len(m[0]), text)
            match = pattern.search(masked)
            if not match:
                continue
        found.append((key, SUBJECTS[key][1], match[0]))
    return found


def ensure_revision(db):
    db.execute("INSERT INTO settings VALUES('lexicon_revision',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (LEXICON_REVISION,))


def tag_recording(db, row):
    version = row["active_version"]
    duration = row["duration_ms"]
    counts = {"animal": 0, "subject": 0}
    previous = None
    db.execute("DELETE FROM subject_mention WHERE recording_id=? AND revision=?", (row["id"], LEXICON_REVISION))
    for s in db.execute("SELECT id,start_ms,end_ms,text FROM segment WHERE version=? AND trim(text)<>'' ORDER BY ordinal",
                        (version,)):
        text = s["text"].replace("’", "'").strip()
        if text == previous:
            continue  # Decoder loops repeat a line; count it once.
        previous = text
        start, end = s["start_ms"], s["end_ms"]
        timed = start is not None and end is not None and 0 <= start < end and (duration is None or end <= duration)
        hits = [("animal", *hit) for hit in animals_in(text)] + [("subject", *hit) for hit in subjects_in(text)]
        for facet, value, family, surface in hits:
            db.execute("""
                INSERT OR IGNORE INTO subject_mention(recording_id,version,segment_id,facet,value,family,surface,
                    start_ms,end_ms,revision) VALUES (?,?,?,?,?,?,?,?,?,?)
            """, (row["id"], version, s["id"], facet, value, family, surface,
                  start if timed else None, end if timed else None, LEXICON_REVISION))
            counts[facet] += 1
    mark(db, row["id"], "lexicon", LEXICON_REVISION, version, detail=f'{{"animals":{counts["animal"]},"subjects":{counts["subject"]}}}')
    return counts


def run_lexicon(db, announce, *, recording_ids=None):
    with db:
        ensure_revision(db)
    rows = db.execute("""
        SELECT r.* FROM recording r WHERE r.present=1 AND r.active_version IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM stage s WHERE s.recording_id=r.id AND s.name='lexicon' AND s.revision=?
            AND s.input_key=r.active_version AND s.status='complete')
        ORDER BY r.thread,r.stamp_local
    """, (LEXICON_REVISION,)).fetchall()
    if recording_ids is not None:
        rows = [row for row in rows if row["id"] in set(recording_ids)]
    totals = {"animal": 0, "subject": 0}
    for i, row in enumerate(rows, 1):
        with db:
            counts = tag_recording(db, row)
        for key in totals:
            totals[key] += counts[key]
        if i % 500 == 0:
            announce(f"Lexicon tagged {i:,}/{len(rows):,} recordings")
    return {"revision": LEXICON_REVISION, "recordings": len(rows), "animal_mentions": totals["animal"],
            "subject_mentions": totals["subject"]}
