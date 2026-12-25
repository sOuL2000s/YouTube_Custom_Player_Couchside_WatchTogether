"""Words for the party games (social.py): Draw and Guess, Sketch Phone, Word Agents, Dumb Charades, Imposter.

Nothing is downloaded. There are more than 700 hand-picked words in categories, and generators that combine them
("a sleepy penguin", "a pirate riding a bicycle in the rain") into far more prompts than any room can play through. A
Picker remembers what a room has already had, so nothing comes back until its list is used up. People can also add
words of their own.
"""
import random
import re
import unicodedata

_W = lambda s: tuple(x.strip() for x in s.replace("\n", " ").split(",") if x.strip())   # noqa: E731

CATEGORIES = {
    "Animals": _W("""cat, dog, elephant, tiger, lion, giraffe, zebra, monkey, rabbit, horse, cow, goat, sheep, pig, camel, bear, panda, koala, kangaroo, fox,
        wolf, deer, squirrel, mouse, hedgehog, bat, crocodile, snake, lizard, turtle, frog, duck, swan, peacock, parrot, owl, eagle, crow, penguin, ostrich,
        flamingo, chicken, rooster, fish, shark, whale, dolphin, octopus, crab, lobster, starfish, jellyfish, seahorse, snail, spider, scorpion, ant, bee,
        butterfly, caterpillar, dragonfly, mosquito, ladybug, grasshopper, rhinoceros, hippopotamus, gorilla, sloth, otter, seal, walrus, donkey, buffalo,
        chameleon, cheetah, leopard, hyena, raccoon, skunk, beaver, porcupine, turkey, pigeon, woodpecker, pelican, worm, dinosaur"""),
    "Food": _W("""apple, banana, mango, orange, grapes, pineapple, watermelon, strawberry, cherry, coconut, lemon, papaya, guava, carrot, potato, tomato, onion,
        garlic, chilli, corn, mushroom, pumpkin, cabbage, peas, broccoli, egg, bread, butter, cheese, milk, rice, noodles, pasta, pizza, burger, sandwich,
        french fries, hot dog, taco, soup, salad, samosa, dosa, idli, biryani, chapati, paratha, jalebi, gulab jamun, rasgulla, laddu, pani puri, momo, kebab,
        omelette, pancake, waffle, cake, cupcake, donut, cookie, chocolate, ice cream, popcorn, candy, lollipop, honey, jam, coffee, tea, lassi, juice,
        milkshake, sushi, spring roll, cheesecake, croissant, peanut, pickle, papad"""),
    "Things at home": _W("""chair, table, bed, sofa, lamp, clock, mirror, window, door, key, lock, curtain, carpet, pillow, blanket, bucket, mug, bottle, plate,
        spoon, fork, knife, pan, pressure cooker, kettle, toaster, oven, fridge, washing machine, fan, air conditioner, light bulb, candle, matchbox, broom,
        mop, dustbin, toothbrush, toothpaste, soap, shampoo, towel, comb, hair dryer, scissors, needle, button, iron, hanger, wardrobe, drawer, shelf, stairs,
        ladder, hammer, screwdriver, nail, saw, drill, tape, rope, battery, plug, switch, remote control, television, radio, telephone, computer, laptop,
        keyboard, headphones, camera, printer, calculator, book, newspaper, pencil, pen, eraser, ruler, notebook, envelope, stamp, umbrella, backpack,
        suitcase, wallet, purse, basket, flower pot, chimney, bathtub, shower, tap"""),
    "Clothes": _W("""shirt, trousers, jeans, skirt, dress, sari, kurta, turban, jacket, coat, raincoat, sweater, scarf, tie, bow tie, belt, hat, cap, helmet,
        crown, glasses, sunglasses, glove, sock, shoe, sandal, boot, high heels, slippers, ring, necklace, earring, bangle, wristwatch, pocket, zip, apron,
        uniform, swimsuit, pyjamas, mask, ribbon"""),
    "Places": _W("""school, hospital, library, museum, temple, church, mosque, castle, palace, lighthouse, bridge, tunnel, airport, railway station, bus stop,
        harbour, factory, farm, garden, park, playground, zoo, circus, cinema, theatre, stadium, swimming pool, beach, island, desert, forest, jungle, mountain,
        volcano, waterfall, river, lake, cave, village, city, market, supermarket, restaurant, bakery, bank, post office, police station, prison, hotel, office,
        kitchen, bathroom, bedroom, balcony, roof, basement, garage, laboratory, space station, moon, igloo, tent, treehouse, windmill, pyramid, Taj Mahal,
        Eiffel Tower, Great Wall, Howrah Bridge, gas station, haunted house, crossroads"""),
    "Jobs": _W("""doctor, nurse, dentist, teacher, farmer, chef, waiter, baker, butcher, tailor, barber, carpenter, plumber, electrician, mechanic, painter,
        builder, engineer, scientist, astronaut, pilot, sailor, driver, postman, police officer, firefighter, soldier, judge, lawyer, thief, spy, detective,
        actor, singer, dancer, drummer, guitarist, magician, clown, juggler, photographer, writer, journalist, librarian, gardener, fisherman, shopkeeper,
        cashier, king, queen, prince, princess, knight, pirate, cowboy, ninja, wizard, witch, cricketer, footballer, boxer, wrestler, referee, lifeguard"""),
    "Transport": _W("""car, bus, truck, train, tram, bicycle, motorcycle, scooter, auto rickshaw, taxi, van, tractor, ambulance, fire engine, police car, boat,
        ship, submarine, canoe, sailboat, aeroplane, helicopter, hot air balloon, parachute, rocket, skateboard, roller skates, sledge, cable car, bullock cart,
        bulldozer, crane, wheel, steering wheel, traffic light, anchor, rowing boat, jet ski, wheelchair, shopping trolley"""),
    "Sport and play": _W("""cricket, football, basketball, tennis, badminton, hockey, table tennis, chess, carrom, bowling, boxing, wrestling, archery, swimming,
        diving, surfing, skiing, skating, cycling, running, yoga, weightlifting, golf, fishing, kite, yo-yo, marbles, swing, slide, seesaw, balloon, doll,
        teddy bear, toy train, jigsaw puzzle, playing cards, dice, dartboard, trophy, medal, whistle, trampoline, skipping rope, hide and seek, tug of war,
        kabaddi, hula hoop, snowman, sandcastle, rollercoaster, ferris wheel, carousel, fireworks"""),
    "Nature": _W("""sun, moon, star, cloud, rain, rainbow, lightning, snow, snowflake, wind, storm, tornado, fire, smoke, tree, leaf, flower, rose, sunflower,
        lotus, cactus, grass, bamboo, palm tree, root, branch, seed, stone, rock, sand, wave, hill, ice, icicle, puddle, sunrise, sunset, planet, Saturn, comet,
        earthquake, flood, shadow, nest, spider web, feather, shell, bone, egg shell, honeycomb"""),
    "Body": _W("""eye, ear, nose, mouth, tooth, tongue, lips, hair, beard, moustache, eyebrow, neck, shoulder, elbow, hand, finger, thumb, fist, knee, foot, toe,
        heart, brain, skeleton, skull, stomach, muscle, ponytail, wrinkle, footprint, fingerprint, shadow puppet, tears, smile"""),
    "Fantasy and stories": _W("""ghost, vampire, zombie, werewolf, mummy, monster, dragon, unicorn, mermaid, fairy, giant, genie, robot, alien, UFO, time machine,
        magic wand, magic carpet, crystal ball, treasure chest, treasure map, sword, shield, bow and arrow, catapult, throne, dungeon, scarecrow, superhero,
        invisible man, cyclops, phoenix, broomstick, potion, haunted doll, flying saucer, angel, devil, Santa Claus, snow globe"""),
    "Ideas and feelings": _W("""love, anger, fear, surprise, dream, nightmare, sleep, hunger, thirst, headache, hiccup, sneeze, laughter, silence, music, noise,
        birthday, wedding, holiday, party, exam, homework, traffic jam, internet, password, selfie, message, queue, secret, gift, luck, time, money, heatwave,
        monsoon, winter, gravity, magnet, electricity, reflection, echo, balance, race, victory, friendship, gossip, joke, lie, promise, idea"""),
}

ALL = tuple(dict.fromkeys(w for ws in CATEGORIES.values() for w in ws))
HARD = CATEGORIES["Ideas and feelings"] + _W("""crossword, bodyguard, babysitter, sleepwalking, seasick, photosynthesis, eclipse, black hole, jet lag, bungee jumping,
    parallel parking, goosebumps, stage fright, brainstorm, bookworm, couch potato, night owl, power cut, buffering, screenshot, software update,
    wifi signal, group photo, lost and found, sold out, last bench, tuition class, evening walk, street food, midnight snack, alarm clock, pickpocket, eavesdropping,
    tightrope walker, ventriloquist, bubble wrap, domino effect, optical illusion, treadmill, karaoke, stand-up comedy, blind date, first day at school""")

ADJECTIVES = _W("""sleepy, angry, tiny, giant, dancing, flying, invisible, frozen, burning, melting, sad, happy, scared, hungry, fat, skinny, old, baby, robot, zombie,
    ninja, pirate, royal, wet, muddy, broken, haunted, electric, wooden, golden, spotted, striped, hairy, bald, muscular, dizzy, lazy, jealous, shy, sneezing, crying,
    laughing, singing, exploding, upside-down, two-headed, underwater, polite, confused, rich""")
WHO = _W("""a cat, a dog, an elephant, a tiger, a monkey, a penguin, a giraffe, a cow, a crocodile, an octopus, a chicken, a panda, a snail, a frog, a camel, a shark,
    a grandmother, a baby, a doctor, a chef, a pirate, a ninja, an astronaut, a cricketer, a policeman, a clown, a wizard, a vampire, a ghost, a robot, an alien,
    a king, a mermaid, a superhero, a teacher, a barber, a taxi driver, a magician, a dinosaur, a zombie, Santa Claus, a farmer, a snowman, a dragon""")
DOING = _W("""riding a bicycle, eating noodles, playing the guitar, flying a kite, taking a selfie, brushing its teeth, driving an auto rickshaw, cooking biryani,
    reading a newspaper, doing yoga, playing cricket, climbing a ladder, watching a horror movie, running from bees, stuck in a lift, painting a fence,
    washing a car, sleeping on a sofa, lifting weights, chasing a bus, proposing with a ring, blowing out birthday candles, walking a tightrope, slipping on a banana peel,
    eating pani puri, talking on the phone, fighting a mosquito, building a sandcastle, surfing a big wave, hiding under a bed, giving a speech, getting a haircut,
    fishing, juggling eggs, playing chess, writing an exam, dancing at a wedding, fixing a tap, opening a gift, crying over onions, carrying a fridge, arguing with a parrot""")
WHERE = _W("""on the moon, in the rain, in a crowded train, at the beach, on a roof, in a library, at a wedding, underwater, inside a volcano, in the jungle, at school,
    in a supermarket, on a rollercoaster, in a hospital, on top of a mountain, in a haunted house, at the zoo, in a cinema, at the airport, in the desert, on a boat,
    in space, in the bathroom, on a cloud, in a traffic jam, at a football match, during an earthquake, in a tiny car, at midnight, in the snow""")

FILMS_HINDI = _W("""Sholay, Mughal-E-Azam, Deewaar, Don, Anand, Golmaal, Chupke Chupke, Mr India, Qayamat Se Qayamat Tak, Maine Pyar Kiya, Dilwale Dulhania Le Jayenge,
    Hum Aapke Hain Koun, Kuch Kuch Hota Hai, Kabhi Khushi Kabhie Gham, Dil Chahta Hai, Lagaan, Gadar, Devdas, Koi Mil Gaya, Krrish, Munna Bhai MBBS, Lage Raho Munna Bhai,
    Kal Ho Naa Ho, Main Hoon Na, Veer-Zaara, Swades, Black, Dhoom, Bunty Aur Babli, Rang De Basanti, Hera Pheri, Phir Hera Pheri, Bhool Bhulaiyaa, Om Shanti Om, Chak De India,
    Taare Zameen Par, Jab We Met, Welcome, Partner, Ghajini, Rock On, 3 Idiots, Wake Up Sid, Dabangg, Band Baaja Baaraat, Zindagi Na Milegi Dobara, Singham, Bodyguard, Agneepath,
    Barfi, Kahaani, English Vinglish, Gangs of Wasseypur, OMG Oh My God, Yeh Jawaani Hai Deewani, Chennai Express, Bhaag Milkha Bhaag, The Lunchbox, Queen, PK, Haider, Highway,
    Piku, Bajrangi Bhaijaan, Tamasha, Drishyam, Dangal, Sultan, Airlift, Neerja, Pink, MS Dhoni The Untold Story, Tiger Zinda Hai, Hindi Medium, Andhadhun, Stree, Padmaavat, Raazi,
    Badhaai Ho, Tumbbad, Uri The Surgical Strike, Gully Boy, Article 15, War, Bala, Good Newwz, Chhichhore, Tanhaji, Shershaah, Gangubai Kathiawadi, Brahmastra, Pathaan, Jawan,
    Animal, 12th Fail, Dream Girl, Baahubali, RRR, Pushpa, KGF, Karan Arjun, Baazigar, Andaz Apna Apna, Border, Sarfarosh, Nayak, Bhagam Bhag, Housefull, Golmaal Returns, Fukrey""")
FILMS_BENGALI = _W("""Pather Panchali, Aparajito, Apur Sansar, Charulata, Nayak, Goopy Gyne Bagha Byne, Hirak Rajar Deshe, Sonar Kella, Joi Baba Felunath, Mahanagar, Devi, Jalsaghar,
    Agantuk, Ghare Baire, Saptapadi, Harano Sur, Agni Pariksha, Basanta Bilap, Sare Chuattar, Galpa Holeo Satti, Meghe Dhaka Tara, Ajantrik, Chokher Bali, Autograph, Baishe Srabon,
    Bhooter Bhabishyat, Chander Pahar, Bela Seshe, Praktan, Posto, Haami, Belashuru, Chatushkone, Jaatishwar, Bommkesh Bakshi, Mishawr Rawhoshyo, Uma, Gotro, Vinci Da, Dwitiyo Purush,
    Gumnaami, Tonic, Projapati, Aparajita, Paglu, Khokababu, Amazon Obhijaan, Hemlock Society, Shob Charitro Kalponik, Muktodhara, Patalghar, Chhutir Ghonta""")
FILMS_ENGLISH = _W("""Titanic, Avatar, Jurassic Park, Jaws, The Lion King, Finding Nemo, Toy Story, Frozen, Shrek, Kung Fu Panda, Madagascar, Ice Age, Up, Cars, Ratatouille, Coco,
    Inside Out, Zootopia, Moana, Aladdin, The Jungle Book, Beauty and the Beast, Cinderella, Home Alone, The Matrix, Inception, Interstellar, Gravity, The Martian, Gladiator, Troy,
    Rocky, Rambo, Terminator, Predator, Alien, Men in Black, Independence Day, Star Wars, Star Trek, Back to the Future, Indiana Jones, Harry Potter, The Lord of the Rings, The Hobbit,
    The Hunger Games, Twilight, Pirates of the Caribbean, Spider-Man, Batman Begins, The Dark Knight, Joker, Superman, Iron Man, The Avengers, Black Panther, Doctor Strange, Deadpool,
    Fast and Furious, Mission Impossible, The Godfather, Pulp Fiction, Forrest Gump, Cast Away, The Terminal, The Truman Show, The Mask, Liar Liar, Mr Bean's Holiday, Night at the Museum,
    Jumanji, King Kong, Godzilla, The Mummy, Dracula, It, The Conjuring, Psycho, The Exorcist, Scream, A Quiet Place, Parasite, Oppenheimer, Barbie, Dune, Top Gun, La La Land,
    The Sound of Music, Mary Poppins, The Wizard of Oz, Slumdog Millionaire, Life of Pi, The Shawshank Redemption, Catch Me If You Can, Sherlock Holmes, 127 Hours, The Karate Kid""")
ACT = _W("""brushing your teeth, driving a car, taking a selfie, flying a kite, climbing a ladder, swimming, playing the drums, milking a cow, peeling an onion, eating noodles, shaving,
    changing a light bulb, riding a horse, blowing a balloon, threading a needle, ironing a shirt, bowling in cricket, playing the violin, walking a dog, putting on a sari, tying a shoelace,
    eating something spicy, waiting for a bus, making tea, washing clothes, fishing, sneezing, skipping rope, rowing a boat, parking a car, typing an exam answer, boxing, opening an umbrella,
    sleepwalking, being stuck in a glass box, getting an electric shock, hanging a picture, playing chess, directing traffic, feeding a baby, weightlifting, ice skating, painting a wall,
    rolling chapatis, chasing a chicken, looking for your glasses, a slow motion fight, a shy bride, an angry teacher, a robot running out of battery, a penguin walk, a monkey stealing food""")
CHARADES = {"hindi": ("Hindi films", FILMS_HINDI), "bengali": ("Bengali films", FILMS_BENGALI), "english": ("English films", FILMS_ENGLISH), "act": ("Actions", ACT), "things": ("Animals and jobs", CATEGORIES["Animals"] + CATEGORIES["Jobs"])}

AGENTS = tuple(w for w in ALL if " " not in w and len(w) <= 12) + _W("""match, bat, spring, bolt, bark, bank note, crane, mint, organ, pitch, pupil, palm, scale, seal, spell, stick, strike, suit,
    table, tablet, tie, trip, trunk, tube, watch, wave, web, wind, yard, code, date, deck, draft, drop, field, file, flat, fly, gear, jam, kid, line, litter, log, mole, mouse, net, note, novel,
    paper, park, pass, piece, pin, pipe, plot, point, pool, port, press, record, roll, row, rock, second, shot, sink, sole, sound, square, staff, state, stock, table, temple, tick, train, van, war,
    India, Egypt, Japan, Africa, Paris, London, Kolkata, Himalaya, Ganges, Everest, Amazon, Bollywood, Olympics, Diwali""")
AGENTS = tuple(dict.fromkeys(w for w in AGENTS if " " not in w))


def normal(text):
    """How guesses are compared: case, accents of punctuation, spaces and a leading article do not matter."""
    t = str(text or "").lower().replace("&", " and ").replace("'", "").replace("\u2019", "")
    t = "".join(" " if unicodedata.category(c)[0] in "PSZC" else c for c in t)      # vowel signs of Indian scripts are marks and stay
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^(a|an|the) ", "", t)
    return t.replace(" ", "")


def distance(a, b, limit=2):
    """Edit distance, giving up above `limit`."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[-1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > limit:
            return limit + 1
        prev = cur
    return prev[-1]


def close(guess, word):
    g, w = normal(guess), normal(word)
    slack = 1 if len(w) < 7 else 2
    return bool(g) and g != w and len(w) > 3 and distance(g, w, slack) <= slack


def custom_list(text, limit=300):
    """People's own words: separated by commas or new lines."""
    out = []
    for raw in re.split(r"[,;\n]", text if isinstance(text, str) else ""):
        w = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f<>]", " ", raw)).strip()[:40]
        if normal(w) and w.lower() not in (x.lower() for x in out):
            out.append(w)
        if len(out) >= limit:
            break
    return out


class Picker:
    """Hands out words for one room without repeating itself."""

    def __init__(self, rng=None):
        self.rng = rng or random.SystemRandom()
        self.used = set()

    def one(self, pool):
        pool = [w for w in pool if normal(w)]
        fresh = [w for w in pool if normal(w) not in self.used]
        if not fresh:                                       # all used: this list starts again
            self.used -= {normal(w) for w in pool}
            fresh = pool
        w = self.rng.choice(fresh)
        self.used.add(normal(w))
        return w

    def many(self, pool, n):
        out = []
        n = min(n, len({normal(w) for w in pool if normal(w)}))
        while len(out) < n:
            w = self.one([x for x in pool if x not in out])
            if w not in out:
                out.append(w)
        return out

    def combo(self):
        """An adjective and a noun: tens of thousands of these."""
        nouns = CATEGORIES["Animals"] + CATEGORIES["Food"] + CATEGORIES["Things at home"] + CATEGORIES["Jobs"] + CATEGORIES["Transport"] + CATEGORIES["Fantasy and stories"]
        for _ in range(50):
            w = f"{self.rng.choice(ADJECTIVES)} {self.rng.choice(nouns)}"
            if normal(w) not in self.used:
                break
        self.used.add(normal(w))
        return w

    def sentence(self):
        """Who is doing what, where: tens of thousands of these too."""
        for _ in range(50):
            w = f"{self.rng.choice(WHO)} {self.rng.choice(DOING)}" + (f" {self.rng.choice(WHERE)}" if self.rng.random() < 0.6 else "")
            if normal(w) not in self.used:
                break
        self.used.add(normal(w))
        return w[0].upper() + w[1:]
