"""Optional Gemini storyboard generation. Output is data, never executable code."""
import argparse,json,os,re,urllib.request
from main import CAM,FX,HERE,load
from pathlib import Path

def draft(idea,model,key):
    if not re.fullmatch('[a-zA-Z0-9._-]+',model):
        raise ValueError('Invalid model id')
    prompt=f"""把以下创意写成独立完整的中文海上机器人故事。只返回JSON二维数组，禁止代码。
场景只有小七所在的海上浮标、白鱼号渔船、海水、山脉。不能增加别的场景道具。
可用人物 小七是机器人，阿梨在船上，巡检是无线电，船长获救后在船上。
起因、困境、选择、行动和结果要在画面上体现。18到28镜，避免连续同景别。
每一行严格按 [整数秒数,镜头,说话人,台词,电量,闪光,船靠近程度,黎明程度,雨量,音效]。
建议每镜3到7秒，每秒最多4字，台词不超过25字。留白时说话人和台词都用空字符串。
镜头可选 {CAM}。wide全景 face近景 back背影 radio侧脸 ship船 high俯视 rescue落水救援 dark低机位 two浮标与船 end远离。
五个数值范围均为0到1。rescue镜头有闪光时显示落水者，没闪光时收绳。
音效可选 {FX}。rope必须搭配rescue且无闪光，之后船长会出现在船上。
示例行 {json.dumps(load(HERE/'story.json')[0],ensure_ascii=False)}
创意 {idea}"""
    payload={'contents':[{'parts':[{'text':prompt}]}],
             'generationConfig':{'responseMimeType':'application/json'}}
    req=urllib.request.Request('https://generativelanguage.googleapis.com/v1beta/models/'+model+':generateContent',
        data=json.dumps(payload).encode(),headers={'x-goog-api-key':key,'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=180) as resp:
        result=json.load(resp)
    return json.loads(result['candidates'][0]['content']['parts'][-1]['text'])

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('idea')
    parser.add_argument('--model',required=True)
    parser.add_argument('--out',required=True,type=Path)
    args=parser.parse_args()
    if args.out.exists() or args.out.suffix!='.json':
        parser.error('Choose a new .json output file')
    key=os.getenv('GEMINI_API_KEY')
    if not key:parser.error('Set GEMINI_API_KEY first')
    rows=draft(args.idea,args.model,key)
    from main import validate
    validate(rows)
    with args.out.open('x',encoding='utf8') as f:json.dump(rows,f,ensure_ascii=False,indent=1)
