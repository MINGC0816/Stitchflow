"""Select bounded, attributable knowledge-card evidence for creative recall."""

from __future__ import annotations


def _values(fields, catalog):
    ids = set()
    if not isinstance(fields, dict):
        return ids
    for dimension, values in fields.items():
        if isinstance(values, dict):
            ids.update(tag['id'] for subgroup, group in values.items() if isinstance(group, list)
                       for label in group if (tag := catalog.lookup(dimension, label, subcategory=subgroup)))
        elif isinstance(values, list):
            ids.update(tag['id'] for label in values if (tag := catalog.lookup(dimension, label)))
    return ids


def _segments(result):
    return sorted(
        (part for part in result.get('content_sequence') or [] if isinstance(part, dict)
         and type(part.get('order')) is int and part['order'] > 0
         and isinstance(part.get('function'), str) and part['function'].strip()
         and isinstance(part.get('original_text'), str) and part['original_text'].strip()),
        key=lambda part: part['order'])


def _matched_product(result, catalog, category, use_source, general):
    products = (result.get('fashion_domain') or {}).get('products') or []
    if products:
        fields = [(index, product.get('fashion_fields'))
                  for index, product in enumerate(products) if isinstance(product, dict)
                  and (index == 0 or use_source)]
    else:
        fields = [(0, (result.get('managed_fields') or {}).get('fashion'))]
    parent_match = None
    for index, fields_for_product in fields:
        tags = _values(fields_for_product, catalog)
        if category['id'] in tags:
            return index, tags, True
        if general and use_source and index == 0 and any(
                catalog.tags[tag_id]['dimension_id'] == 'garment_category' and
                catalog.tags[tag_id]['subcategory'] == category['subcategory'] for tag_id in tags):
            parent_match = index, tags, False
    return parent_match


def _relations(result, index, card_id, catalog, original, wanted, strategy_links):
    related, seen = [], set()
    for relation in result.get('knowledge_relations') or []:
        if not isinstance(relation, dict) or relation.get('product_index') not in (index, None):
            continue
        evidence = relation.get('evidence')
        code = relation.get('type_code')
        if (not isinstance(code, str) or not code or not isinstance(evidence, str)
                or not evidence.strip() or evidence not in original):
            continue
        endpoints = []
        for side in ('source', 'target'):
            value = relation.get(side)
            if isinstance(value, dict):
                endpoints.append(catalog.lookup(value.get('dimension'), value.get('value'),
                                                 subcategory=value.get('subcategory')))
        if len(endpoints) != 2 or not all(endpoints):
            continue
        source, target = endpoints
        key = (code, source['id'], target['id'], evidence)
        if key in seen:
            continue
        strategy_match = (code, source['value'], target['value']) in strategy_links
        tag_match = bool({source['id'], target['id']} & wanted)
        related.append((strategy_match or tag_match, {**relation, 'source_card_id': card_id,
                        'source_tag_id': source['id'], 'target_tag_id': target['id']}))
        seen.add(key)
    return related


def _card_candidate(row, catalog, criteria, source, strategy, focus_ids_for, opening_id):
    card_id, result = row['document_id'], row['result']
    scope = strategy.get('categories') or {}
    product = _matched_product(result, catalog, criteria.category, source, scope.get('level2') == [])
    segments = _segments(result)
    if product is None or not segments:
        return None
    index, fashion, exact = product
    shooting = _values((result.get('managed_fields') or {}).get('shooting'), catalog)
    if (shooting | {opening_id(catalog, segments)}) & criteria.forbidden:
        return None

    focus = focus_ids_for(catalog, result.get('focus_tags'))
    focus_hits = [tag_id for tag_id in criteria.focus_ids if tag_id in focus]
    selling = criteria.selling_points & fashion
    explicit_features = criteria.confirmed_facts & fashion
    inferred_features = criteria.inferred_facts & fashion
    preferences = (criteria.explicit_preferences - criteria.selling_points) & fashion
    functions = {stage.get('function') for stage in strategy.get('flow') or []}
    evidence = strategy.get('evidence') or {}
    examples = {(value.get('sequence_order'), value.get('text')) for value in evidence.get('examples') or []
                if isinstance(value, dict) and value.get('card_id') == card_id
                and type(value.get('sequence_order')) is int and isinstance(value.get('text'), str)}
    wanted = criteria.confirmed_facts | criteria.inferred_facts | criteria.explicit_preferences
    wanted |= set(criteria.focus_ids) | focus_ids_for(catalog, (strategy.get('applicability') or {}).get('focus_tags'))
    strategy_links = {(link.get('relation_type'), link.get('source'), link.get('target'))
                      for link in strategy.get('key_relations') or []}
    related = _relations(result, index, card_id, catalog,
                         ''.join(part['original_text'] for part in segments), wanted, strategy_links)
    hints = {catalog.tags[tag_id]['value'] for tag_id in wanted}
    flow_hits = len(functions & {part['function'] for part in segments})
    primary_examples = len(examples & {(part['order'], part['original_text']) for part in segments})

    def segment_rank(part):
        text = part['original_text']
        return (-int((part['order'], text) in examples),
                -int(part['function'] in functions), -sum(label in text for label in hints),
                -int(any(match and relation['evidence'] in text for match, relation in related)),
                -int(isinstance(part.get('technique'), str) and bool(part['technique'].strip())), part['order'])

    ordered = sorted(segments, key=segment_rank)
    reasons = ['strategy_source'] if source else ['independent_search']
    reasons.append('level2_exact' if exact else 'level1_source')
    for hit, reason in ((explicit_features or inferred_features, 'matching_product_features'),
                        (focus_hits, 'matching_focus_tags'), (selling, 'matching_selling_points'),
                        (preferences, 'matching_preferences'), (flow_hits, 'matching_strategy_stages'),
                        (primary_examples, 'quoted_strategy_evidence')):
        if hit:
            reasons.append(reason)
    return {'case_id': card_id, 'title': row.get('title') or card_id, 'analysis_id': row.get('analysis_id'),
            'match_reasons': reasons, 'segments': ordered, 'relations': related, 'features': explicit_features,
            'rank': (-int(exact), -len(explicit_features), -len(inferred_features), -len(focus_hits),
                     tuple(-int(tag_id in focus) for tag_id in criteria.focus_ids),
                     -len(selling), -len(preferences), -primary_examples, -flow_hits,
                     -sum(match for match, _ in related), card_id)}


def _visible_card(candidate, seen_text, limit):
    selected = []
    for part in candidate['segments']:
        text = part['original_text']
        key = ' '.join(text.split())
        if key in seen_text:
            continue
        seen_text.add(key)
        selected.append({'order': part['order'], 'function': part['function'], 'original_text': text,
                         'technique': part['technique'] if isinstance(part.get('technique'), str) else '',
                         'source_card_id': candidate['case_id']})
        if len(selected) == limit:
            break
    if not selected:
        return None
    selected.sort(key=lambda part: part['order'])
    text = '\n'.join(part['original_text'] for part in selected)
    related = [relation for matched, relation in candidate['relations']
               if matched or any(relation['evidence'] in part['original_text'] for part in selected)]
    return {**{key: candidate[key] for key in ('case_id', 'title', 'analysis_id', 'match_reasons')},
            'content_sequence': selected, 'text_excerpt': text,
            'techniques': list(dict.fromkeys(part['technique'] for part in selected if part['technique'].strip())),
            'knowledge_relations': related[:3]}


def _materialize(candidates, limit, segments_per_card):
    visible, kept, seen_text = [], [], set()
    for candidate in candidates:
        card = _visible_card(candidate, seen_text, segments_per_card)
        if card is not None:
            kept.append(candidate)
            visible.append(card)
        if len(visible) == limit:
            break
    return visible, kept


def _features(candidates):
    return set().union(*(candidate['features'] for candidate in candidates))


def retrieve_knowledge_cards(rows, catalog, criteria, selected, limit, segments_per_card, *,
                             focus_ids_for, opening_id):
    if criteria.category is None:
        return [], {'independent_search': False, 'source_cards': 0, 'supplemental_cards': 0,
                    'uncovered_feature_ids': []}
    strategy = selected['card'] if selected else {}
    source_ids = set((strategy.get('evidence') or {}).get('source_card_ids') or [])
    def candidates(from_source):
        matches = (_card_candidate(row, catalog, criteria, from_source, strategy, focus_ids_for, opening_id)
                   for row in rows if (row['document_id'] in source_ids) == from_source)
        return sorted((item for item in matches if item), key=lambda item: item['rank'])

    sources = candidates(True)
    visible, kept = _materialize(sources, limit, segments_per_card)
    covered = _features(kept)
    missing = criteria.confirmed_facts - covered
    has_technique = any(card['techniques'] for card in visible)
    supplement = len(kept) < limit or bool(missing) or not has_technique
    if supplement:
        independent = candidates(False)
        visible, kept = _materialize(kept + independent, limit, segments_per_card)
        covered = _features(kept)
        for candidate in independent:
            if candidate in kept:
                continue
            adds_features = bool(candidate['features'] - covered)
            adds_technique = (not any(card['techniques'] for card in visible)
                              and any(part.get('technique') for part in candidate['segments']))
            if not (adds_features or adds_technique):
                continue
            for index in reversed(range(len(kept))):
                replacement = kept[:index] + kept[index + 1:] + [candidate]
                new_visible, new_kept = _materialize(replacement, limit, segments_per_card)
                new_covered = _features(new_kept)
                if len(new_kept) != len(kept) or not covered <= new_covered:
                    continue
                if new_covered > covered or (adds_technique and any(card['techniques'] for card in new_visible)):
                    visible, kept, covered = new_visible, new_kept, new_covered
                    break
    source_count = sum(item['case_id'] in source_ids for item in visible)
    return visible, {'independent_search': supplement, 'source_cards': source_count,
                     'supplemental_cards': len(visible) - source_count,
                     'uncovered_feature_ids': sorted(criteria.confirmed_facts - covered)}
