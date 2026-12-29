"""Host-owned input permissions, separate from immersive capture capabilities."""
DEFAULTS={'keyboard':True,'mouse':True,'immersive_keyboard':True,'immersive_mouse':True}

def validate(value):
    if not isinstance(value,dict) or set(value)!=set(DEFAULTS) or any(type(v) is not bool for v in value.values()):
        raise ValueError('Input policy requires four on/off settings')
    return value.copy()

def options(policy):
    return {'immersiveKeyboard':policy['immersive_keyboard'],'immersiveMouse':policy['immersive_mouse']}

def permitted(message,permissions,policy):
    kind=message.get('type')
    if kind=='release':return True
    if kind in ('key','shortcut','text-input'):
        return permissions['keyboard'] and policy['keyboard'] and (kind!='shortcut' or policy['immersive_keyboard'])
    if kind in ('move','relative-move','button','wheel'):
        return permissions['mouse'] and policy['mouse'] and (not (kind=='relative-move' or message.get('relative') is True) or policy['immersive_mouse'])
    return False
