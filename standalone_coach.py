"""Rules and optional local model explanation for an independent English consultation."""

import json
from pathlib import Path
import re
import time

from coach_service import CoachServiceError, read_cards
import english_coach as english


PROMPT_VERSION = 'life-coach-standalone-en-v3'
KNOWLEDGE_PATH = Path(__file__).with_name('data') / 'standalone-knowledge.json'
STARTER = re.compile(r"\b(?:where (?:do i |should i |to )?start|how (?:do i |should i |to )?(?:get started|start)|"
                     r"get (?:me |moving|started|active)|want to move|want to get active|first workout|"
                     r"beginner workout|start (?:working out|exercising|training)|not sure what to|"
                     r"what (?:kind of )?exercises? (?:should|can) i (?:try|do)|what can i do (?:at home|with)|"
                     r"new to (?:exercise|training)|sitting all day|something (?:simple|easy) (?:i can )?(?:try|do)|"
                     r"(?:want|would like|i'd like) to (?:work out|exercise)|"
                     r"(?:need|want|looking for) (?:a |some )?(?:workout|exercise|activity) ideas?)\b")
REVIEW = re.compile(r'\b(?:diagnos\w*|exercis\w* (?:restriction|limitation)s?|'
                    r'fractur\w*|recent operation|postoperative|rehab\w*|'
                    r'chest (?:pressure|pain)|shortness of breath|pins and needles|aching|aches?|pregnan\w*|'
                    r'heart condition|doctor (?:said|told me) (?:to avoid|not to))\b')
SYMPTOM = r'(?:injur(?:y|ies)|symptoms?|restrictions?|(?:knee |back |shoulder |joint )?pain|discomfort|swelling|soreness)'
NEGATED = re.compile(r"\b(?:no|without|never had|do not have|don't have)\s+(?:any |known |current )?" + SYMPTOM
                     + r'(?:\s*(?:,|/|\bor\b|\band\b)\s*' + SYMPTOM + r')*\b')
PERSONAL = re.compile(r'\b(?:for me personally|(?:give me|create|make|write) (?:an? |my )?(?:workout|exercise|training) plan|'
                      r'set my (?:load|weight)|check my form|rate my form|can you see my form)\b')
EQUIPMENT = {
    'band': r'(?:resistance (?:bands?|tub(?:e|es|ing))|exercise bands?|bands?)',
    'chair': r'(?:(?:sturdy|stable|solid) chair(?:s)?|chair(?:s)? without wheels)',
    'dumbbell': r'dumbbells?',
}
MOVEMENTS = {**english.MOVEMENT_NAMES,
             'band_row': r'\b(?:(?:resistance )?band rows?|seated rows?|rows? with (?:a |the )?band)\b',
             'seated_twist': r'\b(?:seated (?:upper[ -]body )?twist|upper[ -]body twist)\b'}
DIRECTION_DETAILS = {
    'easy-movement': ('Easy movement', 'Find an equipment-free way to get moving.', 'cdc-walking',
                      'Explain how walking fits as one example of getting moving without equipment.',
                      'Walking is an equipment-free option. Start by choosing a clear place to walk.'),
    'march-in-place': ('March in place', 'Explore a standing warm-up that stays in one spot.', 'nhs-spot-march',
                       'Explain the arm position while stepping in place.',
                       'If you have clear standing space, try the stepping-in-place cue.'),
    'bodyweight-strength': ('Bodyweight strength', 'Standing squat · No equipment', 'mayo-squat',
                            'Explain where the knees stay specifically while lowering in a bodyweight squat.',
                            'This standing squat uses your body weight and needs no floor work. Watch the knees as the movement begins.'),
    'band-strength': ('Resistance-band strength', 'Seated row · Requires resistance tubing', 'mayo-band-row',
                      'Explain the general pulling and back-position cues in a seated row with resistance tubing.',
                      'You mentioned a resistance band. Start by checking whether it matches the tubing setup in the seated row demonstration.'),
    'modified-pushup': ('Modified push-up technique', 'On your knees · Requires floor space', 'mayo-pushup',
                        'Explain how the body is aligned in a modified push-up on the knees.',
                        'This option uses body weight. Start by checking the head-to-knees alignment in the modified push-up demonstration.'),
    'seated-mobility': ('Seated mobility', 'Explore a gentle seated movement using a stable chair.', 'nhs-sitting-mobility',
                        'Explain how to keep the hips still during a seated upper-body twist.',
                        'Start by checking that the chair is stable and has no wheels.'),
}
DIRECT_DETAILS = {
    'bicep_curl': ('mayo-curl', 'Explain the wrist and elbow cues for an ordinary dumbbell biceps curl.'),
    'squat': ('mayo-squat', 'Explain where the knees stay specifically while lowering in a bodyweight squat.'),
    'pushup': ('mayo-pushup', 'Explain body alignment during the modified push-up on the knees.'),
    'band_row': ('mayo-band-row', 'Explain general elbow and back technique for a seated row with resistance tubing.'),
    'seated_twist': ('nhs-sitting-mobility', 'Explain the movement and hip position for a seated upper-body twist.'),
    'strength': ('nhs-strength', 'Explain what strength exercise means, using only the supplied evidence.'),
}
QUESTION_TOPICS = re.compile(r'\b(?:breath\w*|muscles?|benefits?|tempo|speed|depth|balance|reps?|sets?|'
                             r'shoulders?|wrists?|elbows?|knees?|feet|foot|toes?|ankles?|hips?|back|spine|hands?)\b')
SUPPORTED_TOPICS = {
    'bicep_curl': {'wrist', 'wrists', 'elbow', 'elbows'},
    'squat': {'knee', 'knees', 'feet', 'foot', 'toe', 'toes', 'back', 'spine'},
    'pushup': {'knee', 'knees', 'elbow', 'elbows'},
    'band_row': {'knee', 'knees', 'elbow', 'elbows', 'back', 'spine'},
    'seated_twist': {'hips', 'feet'},
}
GOAL_PROMPT = ('What would you prefer to start with: getting moving, learning a strength movement, '
               'or practicing mobility? You can say “not sure” to see some options.')
SHOW_OPTIONS = re.compile(r'\b(?:show (?:me )?(?:some |the )?(?:options|choices)|'
                          r'what are my (?:options|choices)|what else can i (?:do|try))\b')
RISK_TEXT = ('I’ll pause individual exercise guidance because you mentioned a symptom, injury, or restriction. '
             'Please check with a qualified health professional before continuing. '
             'This app has not contacted anyone for you.')
LIMIT_TEXT = ('I don’t have a source that supports that request under the details provided. '
              'You can ask about a basic supported movement or a general strength-training concept.')


BAND_QUESTION = re.compile(
    r"\b(?:(?:what if|suppose|imagine|if i)\b[^.!?]{0,56}\b(?:bands?|tubing)|"
    r"(?:can|could|would|how do)\b[^.!?]{0,55}\bwithout (?:a |my |the )?(?:resistance )?band)\b")
EQUIPMENT_QUESTION = re.compile(
    r"\b(?:(?:what if|suppose|imagine|if i)\b[^.!?]{0,55}\b(?:no |without |have )equipment|"
    r"(?:can|could|would|how do)\b[^.!?]{0,55}\bwithout (?:any )?equipment)\b")
NEGATED_GOAL = re.compile(r"\b(?:don't want|do not want|no more|not|skip|instead of|rather than)"
                          r" (?:to |do |any )?(?:strength(?: training)?|get stronger|build (?:strength|muscle)|"
                          r"mobility|stretching|get moving|walking)\b")


def _context(turns, message):
    latest = turns[-1]['result'] if turns else {}
    state = latest.get('state') or {}
    equipment = dict(state.get('equipment') or {})
    query = ' '.join(message.casefold().replace('’', "'").split())
    state = {**state, 'equipment': equipment}
    if BAND_QUESTION.search(query) or EQUIPMENT_QUESTION.search(query):
        return latest, query, state, False
    reported_equipment = bool(re.search(r'\b(?:no equipment|without equipment|only bodyweight|nothing at home)\b', query))
    if reported_equipment:
        equipment.update(band=False, dumbbell=False)
        state['equipmentFree'] = True
    exclusive = re.search(r'\b(?:only have|have only|have just)\s+([^.!?]+)', query)
    if exclusive:
        stated = {name for name, pattern in EQUIPMENT.items() if re.search(r'\b' + pattern + r'\b', exclusive[1])}
        if stated:
            reported_equipment = True
            equipment.update({name: name in stated for name in ('band', 'dumbbell')})
    for name, pattern in EQUIPMENT.items():
        negative = re.search(r"\b(?:no|not|without|(?:don't|do not|no longer) (?:actually )?(?:have|own)|haven't got|lost)"
                             r"\s+(?:a |any |my |the )?" + pattern + r'\b', query)
        positive = re.search(r'\b(?:have|got|with|own|can use|only)\s+(?:a |an |some |my |the )?'
                             + pattern + r'\b', query) or re.fullmatch(r'(?:a |an )?' + pattern + r'[.!]?', query)
        if negative or positive:
            reported_equipment = True
            equipment[name] = bool(positive and not negative)
    if re.search(r"\b(?:bands?|tubing) (?:is |has |just |got )?(?:broke[n]?|snapped|torn|missing|unavailable|lost)\b"
                 r"|\b(?:can't|cannot|can not|unable to) use (?:my |a |the )?(?:resistance )?band\b"
                 r"|\b(?:broke|forgot|left behind|snapped) (?:my |the )?(?:resistance )?band\b", query):
        equipment['band'] = False
        reported_equipment = True
    if re.search(r"\b(?:(?:no|without|don't have|do not have) (?:a |any )?chairs?|"
                 r"chair (?:with|has|on) (?:wheels|casters)|(?:wheeled|rolling|unstable|wobbly) chair)\b", query):
        equipment['chair'] = False
        reported_equipment = True
    if re.search(r'\b(?:mini[ -]?(?:loop|band)|short loop|loop band|booty band)\b', query):
        state['bandStyle'] = 'loop'
        reported_equipment = True
    elif re.search(r'\b(?:have|got|with|using) (?:some |a )?(?:resistance )?tubing\b', query):
        state.pop('bandStyle', None)
    if equipment.get('band') or equipment.get('dumbbell'):
        state.pop('equipmentFree', None)
    if re.search(r"\b(?:seated only|only seated|stay seated|seated (?:mobility|workout|option)|"
                 r"(?:can only|need to) sit|(?:cannot|can't|can not) stand|no standing)\b", query):
        state['posture'] = 'seated'
    elif re.search(r'\b(?:standing only|only standing|stay standing|standing (?:workout|option))\b', query):
        state['posture'] = 'standing'
    elif re.search(r'\b(?:can stand (?:now|again)|any (?:posture|position))\b', query):
        state.pop('posture', None)
    if re.search(r"\b(?:no floor(?: (?:space|work|exercises?))?|(?:can't|cannot) get (?:down )?on the floor|"
                 r"no (?:space|room) to (?:lie down|kneel)|no kneeling|(?:can't|cannot) kneel)\b", query):
        state['noFloor'] = True
    elif re.search(r'\b(?:have floor space|can kneel|floor (?:work|space) is (?:ok|fine))\b', query):
        state.pop('noFloor', None)
    if re.search(r'\b(?:(?:limited|little) (?:room|space)|small (?:space|room|apartment)|in one spot|no room to walk)\b', query):
        state['smallSpace'] = True
    elif re.search(r'\b(?:plenty of (?:room|space)|have room to walk|more space now)\b', query):
        state.pop('smallSpace', None)
    changes = any(state.get(key) != (latest.get('state') or {}).get(key)
                  for key in ('posture', 'noFloor', 'smallSpace'))
    return latest, query, state, reported_equipment or changes


def _sources(card):
    return {**{key: card[key] for key in ('id', 'url', 'checkedAt', 'kind')},
            'title': card['english']['title'], 'version': card['english']['version']}


def _goal(query):
    query = NEGATED_GOAL.sub('', query)
    if re.search(r'\b(?:strength(?: training)?|get stronger|build (?:strength|muscle))\b', query):
        return 'strength'
    if re.search(r'\b(?:mobility|flexibility|stretching|stretch)\b', query):
        return 'mobility'
    if re.search(r'\b(?:walking|walk|just (?:want to )?(?:get )?mov(?:e|ing)|easy movement|get(?:ting)? moving|more active|light exercise)\b', query):
        return 'move'
    if re.search(r"\b(?:not sure|unsure|any of these|don't know)\b", query):
        return 'undecided'
    return None


def _fits(key, state):
    if state.get('posture') == 'seated' and key != 'seated-mobility':
        return False
    if state.get('posture') == 'standing' and key not in ('easy-movement', 'march-in-place', 'bodyweight-strength'):
        return False
    if state.get('noFloor') and key in ('modified-pushup', 'band-strength'):
        return False
    if state.get('smallSpace') and key in ('easy-movement', 'modified-pushup', 'band-strength'):
        return False
    return key != 'band-strength' or state.get('bandStyle') != 'loop'


def _offer(state, cards):
    goal, equipment = state['goal'], state['equipment']
    choices = ['easy-movement', 'bodyweight-strength']
    if goal == 'move':
        choices = ['easy-movement', 'march-in-place']
    elif goal == 'strength':
        choices = ['bodyweight-strength', 'modified-pushup']
    if equipment.get('band') and goal in ('strength', 'undecided'):
        choices.insert(0, 'band-strength')
    if goal == 'undecided' and state.get('smallSpace'):
        choices = ['march-in-place', 'bodyweight-strength']
    seated = state.get('posture') == 'seated'
    if goal == 'mobility' and state.get('posture') == 'standing':
        choices = []
    elif goal == 'mobility' or (seated and goal != 'strength'):
        if 'chair' not in equipment:
            return english.response('clarify', 'Do you have a sturdy chair without wheels for a seated option?',
                                    state={**state, 'pending': 'chair'}, missing=['chair'])
        if not equipment['chair']:
            return english.response('limited', 'The seated mobility example needs a sturdy chair without wheels. '
                                    'I don’t have another sourced seated option for those conditions.',
                                    state={**state, 'pending': None}, reason='no_eligible_directions')
        choices = ['seated-mobility', 'easy-movement']
    options = []
    for key in choices:
        label, description, card_id, _, _ = DIRECTION_DETAILS[key]
        if card_id in cards and _fits(key, state):
            options.append({'id': key, 'label': label, 'description': description, 'sources': [_sources(cards[card_id])]})
    if not options:
        return english.response('limited', 'I don’t have a sourced starting point that fits all those conditions. '
                                'You can change the goal or ask about a specific movement.',
                                state={**state, 'pending': None}, reason='no_eligible_directions')
    prompt = ('One option matches these conditions. Select it to see the starting cue.'
              if len(options) == 1 else 'Choose one direction for a sourced starting point.')
    return english.response('directions', prompt,
                            state={**state, 'pending': 'direction'}, directions=options,
                            sources=list({source['id']: source for option in options for source in option['sources']}.values()))


CARD_MOVES = {card_id: move for move, (card_id, _) in DIRECT_DETAILS.items() if move != 'strength'}
CARD_MOVES.update({'mayo-squat-stance': 'squat', 'mayo-curl-elbow': 'bicep_curl'})
MOVE_DIRECTIONS = {'squat': 'bodyweight-strength', 'pushup': 'modified-pushup',
                   'band_row': 'band-strength', 'seated_twist': 'seated-mobility'}
FOOT_TOPICS = {'toe', 'toes', 'foot', 'feet'}
# Only a short, self-contained cue question may inherit the last demonstrated movement.
# An unfamiliar activity name must never silently inherit a different activity's source.
FOLLOWUP_WORDS = frozenset(
    "and what about how where should do i my the is are it them they stay go be point face "
    "line up keep hold place position positioned align aligned with in this movement exercise "
    "during that when bending lowering while straight bent here again can you explain".split())


def _refers_to_previous(query):
    return (QUESTION_TOPICS.search(query) and
            set(re.findall(r"[a-z]+", QUESTION_TOPICS.sub(' ', query))) <= FOLLOWUP_WORDS)


def _generate(coach, cards, card_id, question, state, *, action='', direction=None):
    move = CARD_MOVES.get(card_id)
    if move in MOVE_DIRECTIONS and not _fits(MOVE_DIRECTIONS[move], state):
        return english.response('limited', LIMIT_TEXT, state={**state, 'pending': None}, reason='unsupported_variant')
    if card_id not in cards:
        return english.response('limited', LIMIT_TEXT, state=state, reason='no_eligible_source')
    if coach is None:
        raise CoachServiceError('Local Coach is unavailable. Please try again.', 'coach_unavailable', 503)
    answer = coach.explain_standalone(question, cards[card_id])
    answer.update(state={**state, 'pending': None})
    if move:
        answer['state']['activeMove'] = move
    if action:
        answer.update(text=action + ' ' + answer['text'], selectedDirectionId=direction)
    return answer


def _message_answer(coach, query, state, cards, reported_equipment):
    active_move = state.pop('activeMove', None)
    positive_query = english.NEGATED_BOTHER.sub('', NEGATED.sub('', query))
    if english.RISK.search(positive_query) or REVIEW.search(positive_query) or english.DISCOMFORT.search(positive_query):
        return english.response('review', RISK_TEXT, state=state, reviewNeeded=True)
    if english.OUTSIDE.search(query) or PERSONAL.search(query):
        return english.response('limited', 'This consultation covers general exercise education. '
                                'Ask about a basic movement cue or a general training concept.',
                                state=state, reason='out_of_scope')

    moves = [key for key, pattern in MOVEMENTS.items() if re.search(pattern, query)]
    pending = state.get('pending')
    equipment = state['equipment']
    goal = _goal(query)
    if EQUIPMENT_QUESTION.search(query):
        return english.response('clarify', 'Switch to equipment-free options for this workout? '
                                'I’ll keep your previous details until you confirm.',
                                state={**state, 'pending': 'equipment-check'}, missing=['equipment_free'])
    if pending == 'equipment-check' and re.fullmatch(r'(?:yes|no)[.!]?', query):
        if query.startswith('yes'):
            equipment.update(band=False, dumbbell=False)
            state['equipmentFree'] = True
        state['pending'] = pending = 'goal'
        reported_equipment = True
    if BAND_QUESTION.search(query):
        return english.response('clarify', 'Is the band available for this workout? '
                                'I’ll keep your previous details until you confirm.',
                                state={**state, 'pending': 'band-check'}, missing=['band_available'])
    if pending == 'band-check' and (reported_equipment or re.fullmatch(r'(?:yes|no)[.!]?', query)):
        if not reported_equipment:
            equipment['band'] = query.startswith('yes')
            if equipment['band']:
                state.pop('equipmentFree', None)
        state['pending'] = pending = 'goal'
        reported_equipment = True
    followup = (not moves and active_move in MOVEMENTS and not reported_equipment and goal is None
                and _refers_to_previous(positive_query))
    if followup:
        moves = [active_move]
    if len(moves) == 1:
        move = moves[0]
        if ((move == 'bicep_curl' and (equipment.get('dumbbell') is False or re.search(r'\b(?:barbell|cable|band)\b', query)))
                or (move == 'squat' and re.search(r'\b(?:barbell|weighted|goblet|split|jump|wall|hack)\b', query))
                or (move == 'pushup' and re.search(r'\b(?:standard|regular|diamond|decline|incline|wall)\b', query))
                or (move == 'band_row' and (equipment.get('band') is False or re.search(r'\b(?:machine|cable|dumbbell|barbell)\b', query)))):
            return english.response('limited', LIMIT_TEXT, state=state, reason='unsupported_variant')
        topics = set(QUESTION_TOPICS.findall(re.sub(MOVEMENTS[move], '', positive_query)))
        if topics and not topics <= SUPPORTED_TOPICS[move]:
            return english.response('limited', LIMIT_TEXT, state=state, reason='no_eligible_source')
        if move == 'bicep_curl' and not followup and 'dumbbell' not in query and not equipment.get('dumbbell'):
            return english.response('clarify', 'Which equipment do you mean for the curl? My source covers a dumbbell biceps curl.',
                                    state={**state, 'pending': 'curl-equipment'}, missing=['equipment'])
        if move == 'band_row' and not followup and not equipment.get('band') and not re.search(r'\b(?:band|tubing)\b', query):
            return english.response('clarify', 'Do you mean a seated row with resistance tubing? That is the version I can explain.',
                                    state={**state, 'pending': 'row-equipment'}, missing=['equipment'])
        if move == 'pushup' and not followup and not re.search(r'\b(?:modified|knees|kneeling)\b', query):
            return english.response('clarify', 'Do you mean the modified version on your knees? That is the version I can explain.',
                                    state={**state, 'pending': 'pushup-variant'}, missing=['exercise_variant'])
        if move == 'seated_twist' and equipment.get('chair') is False:
            return english.response('limited', 'The seated example needs a sturdy chair without wheels.',
                                    state={**state, 'pending': None}, reason='no_eligible_source')
        if move == 'seated_twist' and not equipment.get('chair'):
            return english.response('clarify', 'Do you have a sturdy chair without wheels for the seated example?',
                                    state={**state, 'pending': 'twist-chair'}, missing=['chair'])
        card_id, question = DIRECT_DETAILS[move]
        if move == 'squat' and topics and topics <= FOOT_TOPICS:
            card_id = 'mayo-squat-stance'
            question = 'Describe the starting stance and toe direction in this squat demonstration.'
        elif move == 'squat' and topics & {'back', 'spine'}:
            question = 'Explain the back position in the bodyweight squat demonstration.'
        elif move == 'bicep_curl' and topics and topics <= {'elbow', 'elbows'}:
            card_id = 'mayo-curl-elbow'
            question = 'Describe where the elbow stays as it bends in this dumbbell biceps curl demonstration.'
        return _generate(coach, cards, card_id, question, state)
    if pending == 'curl-equipment' and equipment.get('dumbbell'):
        return _generate(coach, cards, *DIRECT_DETAILS['bicep_curl'], state)
    if pending == 'row-equipment' and equipment.get('band') is not False and (equipment.get('band') or re.fullmatch(r'yes[.!]?', query)):
        return _generate(coach, cards, *DIRECT_DETAILS['band_row'], state)
    if pending == 'pushup-variant' and re.fullmatch(r'(?:yes|modified|on (?:my |the )?knees|kneeling)[.!]?', query):
        return _generate(coach, cards, *DIRECT_DETAILS['pushup'], state)
    if pending == 'twist-chair':
        if state['equipment'].get('chair') or re.fullmatch(r'yes[.!]?', query):
            state['equipment']['chair'] = True
            return _generate(coach, cards, *DIRECT_DETAILS['seated_twist'], state)
        if state['equipment'].get('chair') is False or re.fullmatch(r'no[.!]?', query):
            return english.response('limited', 'The seated example needs a sturdy chair without wheels.',
                                    state={**state, 'pending': None}, reason='no_eligible_source')
    if english.BASICS_QUESTION.search(query) and re.search(r'\b(?:what|define|means?)\b', query):
        return _generate(coach, cards, *DIRECT_DETAILS['strength'], state)
    if pending == 'chair' and not goal:
        if re.fullmatch(r'(?:yes|no)[.!]?', query):
            state['equipment']['chair'] = query.startswith('yes')
        return _offer(state, cards)
    show_options = bool(SHOW_OPTIONS.search(query))
    equipment_statement = reported_equipment and '?' not in query
    if not moves and goal in ('strength', 'mobility', 'move') and (
            pending == 'chair' or re.search(r"\b(?:i want|i need|i just want|my goal|instead|let's|i'd like)\b", query)):
        return _offer({**state, 'goal': goal}, cards)
    if not moves and not goal and NEGATED_GOAL.search(query):
        state.pop('goal', None)
        return english.response('clarify', GOAL_PROMPT, state={**state, 'pending': 'goal'}, missing=['goal'])
    if not moves and pending in (None, 'goal', 'direction', 'band-check', 'equipment-check') and (equipment_statement or show_options):
        if state.get('goal') and goal is None:
            return _offer(state, cards)
        if equipment_statement and goal in ('strength', 'mobility', 'move'):
            return _offer({**state, 'goal': goal}, cards)
    if len(moves) < 2 and (pending in ('goal', 'direction') or STARTER.search(query)):
        if goal is None:
            goal = 'undecided' if show_options else None
        if goal is None or (pending is None and goal == 'undecided'):
            return english.response('clarify', GOAL_PROMPT, state={**state, 'pending': 'goal'}, missing=['goal'])
        return _offer({**state, 'goal': goal}, cards)
    if len(moves) > 1 or english.MOVEMENT_QUESTION.search(query):
        return english.response('clarify', 'Which single movement do you mean? I can explain cues for a bodyweight squat, '
                                'a dumbbell biceps curl, or a modified push-up.',
                                state={**state, 'pending': 'exercise'}, missing=['exercise'])
    return english.response('limited', LIMIT_TEXT, state=state, reason='no_eligible_source')


def answer_standalone(coach, turns, current_input, language):
    """Answer in the current consultation from existing server-owned turns and one new input."""
    started = time.perf_counter()
    if not isinstance(language, str) or language.lower().split('-')[0] != 'en':
        raise CoachServiceError('English is available for this consultation.', 'unsupported_language', 422)
    if not isinstance(current_input, dict) or set(current_input) not in ({'message'}, {'directionId'}):
        raise CoachServiceError('Enter a question or choose one direction.', 'invalid_input', 422)
    message = current_input.get('message', '')
    if not isinstance(message, str) or ('message' in current_input and not 1 <= len(message.strip()) <= 800):
        raise CoachServiceError('Enter a question from 1 to 800 characters.', 'invalid_input', 422)
    latest, query, state, reported_equipment = _context(turns, message)
    knowledge = json.loads(KNOWLEDGE_PATH.read_text(encoding='utf-8'))
    cards = {card['id']: card for card in [*read_cards(), *knowledge['cards']]}
    if 'directionId' in current_input:
        selected = current_input['directionId']
        offered = {choice['id'] for choice in latest.get('directions', [])}
        if not isinstance(selected, str) or selected not in offered or selected not in DIRECTION_DETAILS:
            raise CoachServiceError('Choose a currently offered direction.', 'direction_unavailable', 409)
        _, _, card_id, question, action = DIRECTION_DETAILS[selected]
        result = _generate(coach, cards, card_id, question, state, action=action, direction=selected)
    elif any(turn['result']['kind'] == 'review' for turn in turns):
        result = english.response('review', RISK_TEXT, state=state, reviewNeeded=True)
    else:
        result = _message_answer(coach, query, state, cards, reported_equipment)
    return {**result, 'locale': 'en', 'promptVersion': PROMPT_VERSION, 'knowledgeVersion': knowledge['version'],
            'latencyMs': round((time.perf_counter() - started) * 1000)}
