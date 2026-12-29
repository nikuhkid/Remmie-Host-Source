"""Small native-Tk controls; no UI framework or runtime dependency added."""
import math
import tkinter as tk
from tkinter import ttk

OPUS_PRESETS=(
    (32,'Voice · lowest bandwidth'), (48,'Voice · low bandwidth'),
    (64,'Compact · reduced music detail'), (96,'Balanced'), (128,'Good'),
    (160,'Very good'), (192,'High · standard'), (256,'Very high'), (320,'Extreme'),
)

def opus_choices():
    return [(f'{rate} kbps · {label}',str(rate)) for rate,label in OPUS_PRESETS]


def install_switch_style(root,style,background,foreground,accent):
    def image(track,knob,on):
        result=tk.PhotoImage(master=root,width=52,height=26)
        for y in range(26):
            for x in range(44):
                if math.hypot(x-min(31,max(12,x)),y-12.5)<=11.5:result.put(track,(x,y))
                if math.hypot(x-(31 if on else 12),y-12.5)<=8:result.put(knob,(x,y))
        return result
    images=(image('#48566b','#e2e8f0',False),image(accent,'#092c24',True),
            image('#344052','#7f8a9c',False),image('#35665e','#a5bcb4',True))
    root._remmie_switch_images=images
    style.element_create('Remmie.Switch.indicator','image',images[0],
        ('disabled selected',images[3]),('disabled',images[2]),('selected',images[1]),sticky='w')
    def replace(layout):
        return [(('Remmie.Switch.indicator' if name.endswith('.indicator') else name),
                 {**options,**({'children':replace(options['children'])} if 'children' in options else {})})
                for name,options in layout]
    style.layout('Switch.TCheckbutton',replace(style.layout('TCheckbutton')))
    style.configure('Switch.TCheckbutton',background=background,foreground=foreground,
                    font=('Segoe UI',11),padding=(0,4),focuscolor=accent)
    style.map('Switch.TCheckbutton',background=[('active',background)],
              foreground=[('disabled','#7f8a9c')])


class ToggleSwitch(ttk.Checkbutton):
    def __init__(self,parent,**options):
        super().__init__(parent,style='Switch.TCheckbutton',**options)


class MappedChoice(ttk.Combobox):
    """Read-only labels mapped to an unchanged settings value, including custom IDs."""
    def __init__(self,parent,variable,choices,unknown,**options):
        self.value_variable=variable;self.label_variable=tk.StringVar(master=parent)
        self.unknown=unknown;self.choices=[];self.mapping={}
        super().__init__(parent,textvariable=self.label_variable,state='readonly',**options)
        self.update_choices(choices)
        self._trace=variable.trace_add('write',lambda *_:self.refresh_label())
        self.bind('<<ComboboxSelected>>',self.selected)
        self.bind('<Destroy>',self.destroyed,add='+')

    def update_choices(self,choices):
        self.choices=list(choices);self.refresh_label()

    def refresh_label(self):
        value=str(self.value_variable.get());choices=list(self.choices)
        if value not in [str(v) for _,v in choices]:choices.append((self.unknown(value),value))
        self.mapping={label:str(v) for label,v in choices}
        self.configure(values=list(self.mapping))
        self.label_variable.set(next(label for label,v in self.mapping.items() if v==value))

    def selected(self,event=None):
        if self.label_variable.get() in self.mapping:self.value_variable.set(self.mapping[self.label_variable.get()])

    def destroyed(self,event):
        if event.widget is self:
            self.value_variable.trace_remove('write',self._trace)
