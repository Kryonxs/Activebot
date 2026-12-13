from pathlib import Path
from card import render,render_png

out=Path(__file__).parent/'examples';out.mkdir(exist_ok=True)
cases=[('delight',13000,None,False),('happy',11000,None,False),('calm',8000,None,False),('doubt',6000,None,False),('sad',4000,None,False),('cry',2000,None,False),('rage',500,None,False),('skull',200,None,False),('frozen',200,None,True),('vip',11000,'vip',False),('support',11000,'support',False),('premium',11000,'premium',False),('premium_low',0,'premium',False)]
for name,rep,priv,frozen in cases:
 args=('StrangeR',rep,[],None,15000,priv,frozen,12584,8*3600+42*60)
 (out/f'{name}.gif').write_bytes(render(*args).getvalue())
 (out/f'{name}.png').write_bytes(render_png(*args).getvalue())
