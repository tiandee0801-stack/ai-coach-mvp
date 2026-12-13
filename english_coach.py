"""Scoped English consultation policy for the portfolio reconstruction."""

import re


PROMPT_VERSION = 'life-coach-english-v1'
MOVEMENT = ('movement-education', 'Movement education', 'movement-education-v1')
BASICS = ('training-basics', 'Training basics', 'training-basics-v1')
MOVEMENT_NAMES = {
    'bicep_curl': r'\b(?:biceps? curls?|dumbbell curls?)\b',
    'squat': r'\bsquats?\b',
    'pushup': r'\bpush[ -]?ups?\b',
}
RISK = re.compile(r'\b(?:pains?|painful|hurts?|hurting|injur(?:y|ies|ed)|swollen|swelling|'
                  r'dizz(?:y|iness)|faint(?:ed|ing)?|chest tightness|numb(?:ness)?|'
                  r'discomfort|sore|soreness|surgery|post[ -]?op)\b')
BODY_PART = (r'(?:knees?|back|shoulders?|elbows?|wrists?|ankles?|hips?|feet|foot|neck|chest|'
             r'joints?|muscles?|legs?|arms?|hands?|heels?|calves|calf|hamstrings?)')
DISCOMFORT = re.compile(
    r'\b(?:' + BODY_PART + r'\b[^.!?]{0,38}\b(?:bother(?:s|ing|ed)?|acting up|plays? up|'
    r'feel(?:s)? (?:a (?:bit|little) )?(?:off|weird|wrong|funny|odd|strange|sensitive|unstable|stiff|tight|uncomfortable)|'
    r"does(?:n't| not) feel right|(?:giving|gives?|gave) (?:me trouble|out|way)|buckl\w+|"
    r"locking|locks|problems?|issues?|trouble|twinges?|stings?|pinch(?:es|ing)?)"
    r'|(?:bother(?:s|ing)?|bad|tricky|stiff|weak|swollen|dodgy|sharp|burning|pinch(?:es|ing)?|twinges?|trouble with)\b[^.!?]{0,28}\b'
    + BODY_PART + r'|uncomfortable|throbbing|tingling|light[ -]?headed|can(?:not|\'t) bear weight)\b')
NEGATED_BOTHER = re.compile(r"\b(?:my |the )?" + BODY_PART +
                            r" (?:is not|isn't|are not|aren't) bothering me(?=[.!?,]|$)")
NEGATED_RISK = re.compile(r"\b(?:no|without|never had|do not have|don't have)\s+"
                          r'(?:any\s+)?(?:pain|discomfort|swelling|soreness)\b')
MOVEMENT_QUESTION = re.compile(r'\b(?:form|technique|position|posture|movement|'
                               r'move|wrists?|elbows?|knees?|feet|hips?|reps?)\b')
BASICS_QUESTION = re.compile(r'\b(?:strength training|resistance training|strength exercise[s]?|'
                             r'muscle-strengthening activit(?:y|ies))\b')
OUTSIDE = re.compile(r'\b(?:diagnos\w*|rehab\w*|recovery program|personal (?:workout|training) plan|'
                     r'prescri\w*|medicat\w*|supplement\w*|calorie\w*|meal plan|'
                     r'how many (?:sets|reps|repetitions)|how (?:much|heavy).*?(?:weight|lift)|'
                     r'(?:add|increase|recommend).{0,20}(?:weight|load|sets|reps))\b')

INSTRUCTIONS = '''Answer in English in one or two short sentences. Closely paraphrase the supplied English
evidence. Use only its explicit statements, including any examples, without adding explanations of benefits,
mechanisms, safety, suitability, or exercise choices. Prior user messages only refer to the question. Do not
mention sources in the prose, URLs, or any actions you took. Return at least one eligible ID in used_sources.'''


def matches_language(message):
    return bool(re.search(r'[A-Za-z]', message) and not re.search(r'[\u3400-\u9fff]', message))


def response(kind, text, **extra):
    return {'kind': kind, 'text': text, 'mode': 'rule-boundary', 'model': None, 'sources': [], **extra}


def consult(context, message, cards):
    """Return a rule response or a single eligible role and small source set."""
    query = message.casefold().replace('’', "'")
    session = context.get('session') or {}
    profile = session.get('profileSnapshot') or context.get('profile') or {}
    current = context.get('currentProfile') or {}
    feedback = session.get('feedback') or {}
    if RISK.search(NEGATED_RISK.sub('', query)) or DISCOMFORT.search(NEGATED_BOTHER.sub('', query)) or 'needs_review' in (
        current.get('limitations'), profile.get('limitations')
    ) or feedback.get('discomfort') in ('yes', 'unsure'):
        return response(
            'review',
            'I’m pausing individual exercise guidance because you mentioned a symptom or a restriction. '
            'Please speak with a qualified professional before continuing the movement. '
            'No professional has been contacted through this demo.',
            reviewNeeded=True,
        ), None, []
    if OUTSIDE.search(query):
        return response('out_of_scope', 'This demo covers general exercise education. It cannot provide an individual '
                        'training, nutrition, or treatment plan.'), None, []

    exercises = [exercise for exercise, pattern in MOVEMENT_NAMES.items() if re.search(pattern, query)]
    latest = (session.get('chats') or [{}])[-1]
    if len(exercises) == 1:
        role = MOVEMENT
        candidates = [card for card in cards if exercises[0] in card.get('exercises', [])]
    elif not exercises and BASICS_QUESTION.search(query):
        role = BASICS
        candidates = [card for card in cards if card['id'] == 'nhs-strength']
    elif len(exercises) > 1 or MOVEMENT_QUESTION.search(query) or (
        latest.get('locale') == 'en' and latest.get('kind') == 'clarify'
    ):
        return response('clarify', 'Which exercise do you mean? This demo can explain general technique for '
                        'dumbbell biceps curls, squats, or push-ups.', missing=['exercise']), MOVEMENT, []
    else:
        candidates = []
        role = None

    eligible = [card for card in candidates if card.get('english') and card.get('kind') == 'external'
                and (not card['english'].get('equipment')
                     or profile.get('equipment') in card['english']['equipment'])]
    if not eligible:
        return response('limited', 'I don’t have a source in this demo that supports this request under the '
                        'confirmed conditions. You can ask about a supported movement or general strength training.',
                        reason='no_eligible_source'), role, []
    return None, role, eligible


def clarification_context(context):
    chats = (context.get('session') or {}).get('chats') or []
    if chats and chats[-1].get('locale') == 'en' and chats[-1].get('kind') == 'clarify':
        return str(chats[-1].get('message') or '')[:500]
    return ''
