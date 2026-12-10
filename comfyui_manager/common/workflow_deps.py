import re

from . import git_utils


def recorded_identity(node):
    properties = node.get('properties')
    if not isinstance(properties, dict):
        return None, None
    cnr_id, aux_id = properties.get('cnr_id'), properties.get('aux_id')
    return cnr_id if isinstance(cnr_id, str) else None, aux_id if isinstance(aux_id, str) else None


def _repository_key(url):
    return git_utils.normalize_url(url).lower().rstrip('/').removesuffix('.git')


def resolve_node_extension(node_name, cnr_id, aux_id, rext_map, preemption_map, patterns, cnr_map):
    ext = preemption_map.get(node_name)
    if ext is not None:
        return ext

    candidates = rext_map.get(node_name)
    if candidates is not None:
        recorded = []
        if cnr_id in cnr_map and cnr_map[cnr_id].get('repository'):
            recorded.append(cnr_map[cnr_id]['repository'])
        if aux_id:
            recorded.append('https://github.com/' + aux_id)
        for repository in recorded:
            for candidate in candidates:
                if _repository_key(candidate) == _repository_key(repository):
                    return candidate
        return candidates[0]

    for pattern, pattern_ext in patterns:
        if re.search(pattern, node_name):
            return pattern_ext

    return None
