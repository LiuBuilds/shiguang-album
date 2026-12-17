# 相册分类测试样图

共 7 张公开样图，仅用于本地开发验证，不随应用分发。图片从 PyPI 发布包直接提取，只改文件名。已比对发布包的 SHA-256，确认所有文件可解码。预期内容用于人工检查结果，不应传入模型。这组样本不能代表家庭相册的实际识别准确率。

| 本地文件 | 源文件 | 内容与预期 | 作者或机构 | 许可 |
| --- | --- | --- | --- | --- |
| 01.png | astronaut.png | 宇航员肖像，人物 | NASA Great Images | 公有领域 |
| 02.png | chelsea.png | 猫，宠物或动物 | Stefan van der Walt | CC0 |
| 03.png | coffee.png | 咖啡，餐饮 | Rachel Michetti | CC0 |
| 04.png | camera.png | 户外摄影师，人物 | Lav Varshney | CC0 |
| 05.jpg | rocket.jpg | 火箭发射，观察对非常见场景的处理 | SpaceX | 公有领域 |
| 07.jpg | china.jpg | 中国建筑，建筑或旅行 | [Daniel Büchele](https://www.flickr.com/photos/danielbuechele/6061409035/) | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) |
| 08.jpg | flower.jpg | 花卉，植物 | [vultilion](https://www.flickr.com/photos/vultilion/6056698931/)；上游署名行另列 danielbuechele | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) |

- 01 至 05 来自 [scikit-image 0.25.2](https://pypi.org/project/scikit-image/0.25.2/#files) 的 `skimage/data`，详见[官方样图说明与许可](https://scikit-image.org/docs/stable/api/skimage.data.html)。
- 07 与 08 来自 [scikit-learn 1.7.2](https://pypi.org/project/scikit-learn/1.7.2/#files) 的 `sklearn/datasets/images`。花卉图在[官方来源文件](https://github.com/scikit-learn/scikit-learn/blob/1.7.2/sklearn/datasets/images/README.txt)中的署名行与所附作者链接不一致，故在此同时保留两项信息。
