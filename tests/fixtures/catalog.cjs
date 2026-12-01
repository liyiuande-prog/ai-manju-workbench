module.exports = {
  "project": {
    "id": "fixture-legacy",
    "title": "Synthetic workbench fixture",
    "dataVersion": 10,
    "era": "Modern",
    "styleName": "3D 半写实国漫",
    "defaultRatio": "16:9",
    "speakers": [],
    "notes": []
  },
  "characters": [
    {
      "id": "char_one",
      "code": "C1",
      "name": "Test character",
      "prompt": "an adult wearing a blue coat"
    }
  ],
  "scenes": [
    {
      "id": "scene_one",
      "code": "S1",
      "name": "Test shop",
      "prompt": "an empty bookshop"
    }
  ],
  "props": [
    {
      "id": "prop_one",
      "code": "P1",
      "name": "Test book",
      "prompt": "a closed book"
    }
  ],
  "videos": [
    {
      "id": "vid_01",
      "code": "V1",
      "title": "First test shot",
      "prompt": "A person enters the bookshop.",
      "duration": 5,
      "defaultRefs": [
        "char_one",
        "scene_one"
      ],
      "defaultChainPrev": false
    },
    {
      "id": "vid_02",
      "code": "V2",
      "title": "Second test shot",
      "prompt": "The person opens a book.",
      "duration": 5,
      "defaultRefs": [
        "char_one",
        "scene_one"
      ],
      "defaultChainPrev": true
    }
  ]
};
