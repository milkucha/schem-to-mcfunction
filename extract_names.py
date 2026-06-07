import re
content = open("spawn_miniature_lundria_temple.mcfunction", encoding="utf-8").read()
names = sorted(set(re.findall(r'Name:"([^"]+)"', content)))
for n in names:
    print(n)
