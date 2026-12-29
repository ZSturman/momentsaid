"""Make a small folder of invented video messages to try the app with: conversation-archive make-demo FOLDER

Every person, place and event is made up. The voices are the ones built into macOS and the picture is a plain color, so
the files can be shown in public. Needs macOS (`say`) and FFmpeg. Nothing outside the folder you name is touched.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import subprocess

VOICES = {"Alex_R": ("Samantha", "0x3d5a80"), "Jordan_M": ("Daniel", "0x81667a"), "Sam_K": ("Karen", "0x588157")}
# (conversation, date and time, zone, sender, words)
MESSAGES = [
    ("Jordan_M", "2023-02-11_09-15-00", "PST", "Alex_R",
     "Hey Jordan. I finally started the job at the science museum in Millbrook. I build the exhibits about "
     "bridges. [[slnc 1100]] My first project is a rope bridge that visitors can tighten themselves. They pull a "
     "handle, and the whole bridge gets stiffer under their feet. [[slnc 1100]] I spent all morning learning how "
     "to tie one single knot. My hands hurt, and I have never been happier about a knot. I am nervous, but in a "
     "good way. Tell me how your week was, and give Pepper a scratch behind the ears from me."),
    ("Jordan_M", "2023-02-11_18-40-00", "PST", "Jordan_M",
     "Congratulations on the museum job! You said you were nervous about the rope bridge. I think you will be "
     "great at it. [[slnc 1100]] Our beagle Pepper ate half a loaf of bread today. I left it on the counter for "
     "one minute. She climbed on a chair, and the chair was not even close to the counter. She is fine. The bread "
     "is not. [[slnc 1100]] My week was quiet. I fixed the fence, I read two books about rivers, and I slept badly"
     " because the wind was so loud. Send me a picture of that knot."),
    ("Jordan_M", "2023-06-03_12-05-00", "PDT", "Alex_R",
     "I am walking to the farmers market, so you may hear some traffic. I have an idea for a story. [[slnc 1100]] "
     "A bookbinder finds out that the last page of every book in the shop comes from a different book. Put "
     "together, the pages make one long letter. [[slnc 1100]] Then the bookbinder looks at the old order list. "
     "Nobody ever ordered those books. There is only an empty line there. I do not know what happens next, but I "
     "have been thinking about it since Tuesday, and I wanted to say it out loud to somebody."),
    ("Jordan_M", "2023-06-04_08-30-00", "PDT", "Jordan_M",
     "I love the bookbinder story. You should write it down this week, before you forget how it feels. [[slnc "
     "1100]] I am driving to work right now, and the bridge is closed again. My question is, who wrote the first "
     "page? Maybe that is the real mystery. Maybe the bookbinder has the wrong list. [[slnc 1100]] Anyway, Pepper "
     "has learned to open the kitchen door. I am proud, and I am also worried. If you have an idea for a dog proof"
     " handle, please tell me soon, because the bread is not safe any more."),
    ("Jordan_M", "2024-01-20_19-45-00", "PST", "Alex_R",
     "The rope bridge opened today! About two hundred people crossed it, and nobody fell. [[slnc 1100]] A little "
     "girl asked me why it does not fall down. I explained tension with two chairs and a scarf. She pulled the "
     "scarf, the chairs moved, and she said, so the bridge is always trying to leave. I am going to put that "
     "sentence on the wall. [[slnc 1100]] That was the best part of my year. I am tired, my feet hurt, and I am "
     "going to eat noodles on the sofa and look at the pictures again."),
    ("Jordan_M", "2024-05-18_10-20-00", "PDT", "Jordan_M",
     "We moved to a small house near the river in Oakhaven. There are still boxes in every room, and I can not "
     "find any of the spoons. [[slnc 1100]] There is a family of otters behind the garden. Pepper barks at the "
     "otters, and the otters do not care at all. One of them looked at her and went on eating. [[slnc 1100]] The "
     "kitchen has a big window, so I can watch the water while I make coffee. You should come and visit in the "
     "summer. We have a spare room, and by then we may even have spoons."),
    ("Sam_K", "2024-05-25_16-10-00", "PDT", "Alex_R",
     "Hi Sam. I have been learning to play the cello for three months. I sound like a door. [[slnc 1100]] A "
     "slightly musical door. My teacher says I should practice slowly, and she says it very slowly, so that I "
     "understand. [[slnc 1100]] The strange thing is that I look forward to it all day. I come home, I put my bag "
     "down, and I play the same four notes for half an hour. The neighbors have been very kind about it. One of "
     "them asked if I was building something. How is the climbing going?"),
    ("Sam_K", "2024-05-26_07-55-00", "PDT", "Sam_K",
     "A musical door is a good start. Every cello player was a door once. [[slnc 1100]] I am at the climbing gym "
     "before work, and it is almost empty, which is my favorite time. I finally finished the blue route on the "
     "back wall. It took me five weeks and a lot of tape. [[slnc 1100]] Yesterday I baked sourdough for the first "
     "time and it was completely flat. You could use it as a plate. My sister ate a piece to be polite, and then "
     "she asked for a glass of water. I will try again on Sunday."),
    ("Jordan_M", "2024-10-06_17-30-00", "PDT", "Jordan_M",
     "It has rained for four days, and the river is right at the edge of the garden. [[slnc 1100]] I measured it "
     "with a stick this morning, and again after lunch, and it went up by the width of my hand. The neighbors say "
     "it does this every autumn and always stops at the old apple tree. I am trusting the apple tree. [[slnc "
     "1100]] The otters are having the best week of their lives. Pepper has decided that she does not like rain, "
     "or grass, or the outside. Call me when you are back from your trip."),
    ("Sam_K", "2025-03-09_14-00-00", "PDT", "Alex_R",
     "Sam, I played my first cello concert. It was four songs in a library, for eleven people and one cat. [[slnc "
     "1100]] The cat left during the second song. I made two mistakes in the third one, and I kept going, and "
     "nobody noticed except my teacher, who smiled at the floor. [[slnc 1100]] I want to do it again. I thought I "
     "would be relieved when it was over, but I sat in the car afterwards and I wished there had been a fifth "
     "song. So now I am learning a fifth song. Thank you for telling me to say yes."),
    ("Sam_K", "2025-03-10_20-25-00", "PDT", "Sam_K",
     "Eleven people is a real concert. The cat has no taste, and you can tell the cat that I said so. [[slnc "
     "1100]] My sourdough finally works. The secret was patience, and a warmer kitchen. I put the bowl next to the"
     " heater, and in the morning it had doubled. I took a picture of it like a proud parent. [[slnc 1100]] I am "
     "going to bring you a loaf on Saturday. Then you can play me the fifth song while I cut the bread. That "
     "sounds like a good afternoon to me."),
    ("Jordan_M", "2025-09-14_11-30-00", "PDT", "Alex_R",
     "I finished the bookbinder story. It is forty pages long, and it took me more than two years. [[slnc 1100]] I"
     " changed the ending. Now the letter is an answer, and the first page is the question. You gave me that idea "
     "when you asked who wrote it, so your name is on the first page. [[slnc 1100]] Would you read it? You can be "
     "honest. If the middle is slow, tell me that the middle is slow. I have read it so many times that I can not "
     "see it any more. There is also a beagle in it now."),
    ("Jordan_M", "2025-09-15_18-00-00", "PDT", "Jordan_M",
     "Yes, send me the bookbinder story tonight. I will read it by the window with a cup of tea, and I will be "
     "honest about the middle. [[slnc 1100]] I saw a heron and three otters this morning. I think the river is "
     "getting cleaner. A woman from the town was taking samples of the water, and she said the same thing. [[slnc "
     "1100]] Pepper is nine years old today. She got a whole slice of bread, on a plate, like a person. She looked"
     " at me as if I had finally understood something. Talk to you soon."),
]


def make_demo(folder):
    for tool, fix in (("say", "It is part of macOS"), ("ffmpeg", "Install it with: brew install ffmpeg"),
                      ("ffprobe", "Install it with: brew install ffmpeg")):
        if not shutil.which(tool):
            raise ValueError(f"The demo needs {tool}, which was not found. {fix}.")
    root = Path(folder).expanduser().resolve()
    if root.exists() and any(root.iterdir()):
        raise ValueError(f"{root} already has files in it. Choose a new or empty folder.")
    for thread, stamp, zone, sender, words in MESSAGES:
        voice, color = VOICES[sender]
        folder = root / f"{thread}_1_of_1"
        folder.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory() as temporary:
            speech = Path(temporary) / "speech.aiff"
            subprocess.run(["say", "-v", voice, "-r", "150", "-o", speech, words], check=True)
            length = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", speech],
                                    check=True, capture_output=True, text=True).stdout.strip()
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=360x640:r=10", "-i", speech,
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-map_metadata", "-1", "-t", length,
                            folder / f"{stamp}_{zone}_{sender}.mp4"], check=True)
    return (f'{len(MESSAGES)} invented recordings are in {root}\n\nNext:\n'
            f'  export CONVERSATION_ARCHIVE_DATA="{root}-data"    # keeps the demo apart from your own archive\n'
            f'  conversation-archive process "{root}" --no-model --speaking\n  conversation-archive serve --open')
