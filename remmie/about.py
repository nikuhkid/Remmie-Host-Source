"""Local product identity and the exact licence texts shipped in this bundle."""
import json,platform
from pathlib import Path
import tkinter as tk
from tkinter import ttk

AUTHOR='nikuhkid'

def catalogue(project):
    root=Path(project).resolve();path=root/'component-licenses/index.json'
    if not path.is_file():return []
    value=json.loads(path.read_text('utf-8-sig'))
    if value.get('format')!=1 or not isinstance(value.get('components'),list):raise ValueError('Unsupported licence catalogue')
    return value['components']

def information(project):
    root=Path(project)
    try:version=(root/'VERSION').read_text('utf-8-sig').strip()
    except OSError:version='Version unavailable'
    try:components=catalogue(root)
    except (OSError,ValueError):components=[]
    return {'version':version,'author':AUTHOR,'machine':platform.node() or 'Machine name unavailable',
            'license_summary':f'{len(components)} component entries with bundled licence/notices references.' if components else 'Licence catalogue is generated when the app is packaged.'}

def licence_text(project,component):
    root=Path(project).resolve();parts=[component['name']+' '+component.get('version',''),
        'Declared licence: '+component.get('license','See bundled licence texts')]
    for name in component.get('files',[]):
        path=(root/name).resolve()
        if not path.is_relative_to(root):raise ValueError('Licence file escaped the application directory')
        raw=path.read_bytes();encoding='utf-16' if raw.startswith((b'\xff\xfe',b'\xfe\xff')) else 'utf-8-sig'
        parts.append('\n'+name+'\n\n'+raw.decode(encoding,errors='replace'))
    if not component.get('files'):parts.append('No separate licence text was included by this component; see its declared metadata above.')
    return '\n'.join(parts)

def open_licenses(parent,project):
    window=tk.Toplevel(parent);window.title('Licences and third-party notices');window.geometry('1040x720');window.transient(parent)
    frame=ttk.Frame(window,padding=18);frame.pack(fill='both',expand=True)
    ttk.Label(frame,text='Bundled component licences',style='Section.TLabel').pack(anchor='w',pady=(0,12))
    ttk.Label(frame,text='Remmie Host is a private project. The original component licence and notice files are shown below.',wraplength=950).pack(anchor='w',pady=(0,12))
    panes=ttk.Panedwindow(frame,orient='horizontal');panes.pack(fill='both',expand=True)
    left=ttk.Frame(panes);right=ttk.Frame(panes);panes.add(left,weight=1);panes.add(right,weight=3)
    tree=ttk.Treeview(left,show='tree',selectmode='browse');tree.pack(side='left',fill='both',expand=True)
    scroll=ttk.Scrollbar(left,orient='vertical',command=tree.yview);scroll.pack(side='right',fill='y');tree.configure(yscrollcommand=scroll.set)
    text=tk.Text(right,wrap='word',font=('Segoe UI',10),padx=14,pady=14);text.pack(side='left',fill='both',expand=True)
    scroll_text=ttk.Scrollbar(right,orient='vertical',command=text.yview);scroll_text.pack(side='right',fill='y');text.configure(yscrollcommand=scroll_text.set)
    components=catalogue(project)
    for index,component in enumerate(components):tree.insert('', 'end',iid=str(index),text=component['name'])
    def selected(event=None):
        selection=tree.selection()
        if not selection:return
        try:value=licence_text(project,components[int(selection[0])])
        except (OSError,ValueError):value='This bundled licence could not be opened. Repair the installation if a file is missing.'
        text.configure(state='normal');text.delete('1.0','end');text.insert('1.0',value);text.configure(state='disabled')
    tree.bind('<<TreeviewSelect>>',selected)
    if components:tree.selection_set('0');selected()
    else:text.insert('1.0','This development checkout has no packaged licence catalogue.');text.configure(state='disabled')
