/**
 * 小精灵形象：仓鼠 / 小猫 / 小狗。
 *
 * 三者共用同一套 CSS 类名（sprite-tail / sprite-legs / sprite-body-group /
 * sprite-arm-left|right / sprite-face / sprite-eye-left|right /
 * sprite-mouth-closed / sprite-mouth-open / sprite-point）和 viewBox，
 * 所以 styles.css 里的动画（走路迈腿、摇尾、瞪眼、张嘴、举手）全部复用，
 * 不需要为新形象再写一份关键帧。
 *
 * 三只都保留「正面 + 大头 + 大眼」的可爱骨架，靠标志性轮廓和配饰区分：
 * 仓鼠 = 圆球 + 圆耳；小猫 = 尖耳炸毛腮 + 铃铛项圈；小狗 = 垂耳 + 眼斑 + 三角巾。
 *
 * 坐标基准沿用仓鼠：身体占 x 24–96、y 30–112；脸在 y 50–70。
 */

export type SpriteAvatarId = "hamster" | "cat" | "dog";

export const SPRITE_AVATARS: { id: SpriteAvatarId; label: string; hint: string }[] = [
  { id: "hamster", label: "小仓鼠", hint: "圆滚滚的蜂蜜色团子" },
  { id: "cat", label: "小猫", hint: "蓝猫团子，铃铛项圈" },
  { id: "dog", label: "小狗", hint: "垂耳奶狗，三角巾吐舌" },
];

export const DEFAULT_AVATAR: SpriteAvatarId = "hamster";

export function isSpriteAvatar(value: unknown): value is SpriteAvatarId {
  return value === "hamster" || value === "cat" || value === "dog";
}

/** 渐变 id 需要唯一：三只同屏时（管理页预览）不会互相覆盖。 */
function FurDefs({ id, stops }: { id: string; stops: [string, string, string] }) {
  return (
    <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stopColor={stops[0]} />
      <stop offset="55%" stopColor={stops[1]} />
      <stop offset="100%" stopColor={stops[2]} />
    </linearGradient>
  );
}

function CheekDef({ id }: { id: string }) {
  return (
    <radialGradient id={id} cx="50%" cy="50%" r="50%">
      <stop offset="0%" stopColor="#ff9fb4" stopOpacity="0.85" />
      <stop offset="100%" stopColor="#ff9fb4" stopOpacity="0" />
    </radialGradient>
  );
}

/** 地面阴影：三只共用。 */
function GroundShadow() {
  return <ellipse cx="60" cy="120" rx="30" ry="5.5" fill="#7a4a24" opacity="0.16" />;
}

/** 小短腿：被拖动时交替迈步。 */
function Legs({ fill }: { fill: string }) {
  return (
    <g className="sprite-legs">
      <ellipse className="sprite-leg sprite-leg-left" cx="45" cy="110" rx="9.5" ry="7.5" fill={fill} />
      <ellipse className="sprite-leg sprite-leg-right" cx="75" cy="110" rx="9.5" ry="7.5" fill={fill} />
    </g>
  );
}

/** 圆滚滚的身体 + 白肚皮：三只共用同一条轮廓，只有毛色不同。 */
function Body({ fur, belly }: { fur: string; belly: string }) {
  return (
    <>
      <path
        d="M60 30C38 30 24 47 24 70c0 26 16 42 36 42s36-16 36-42c0-23-14-40-36-40z"
        fill={fur}
      />
      <ellipse cx="60" cy="92" rx="21" ry="16" fill={belly} />
    </>
  );
}

/** 平时搭在肚皮上的小手。 */
function Arms({ fill }: { fill: string }) {
  return (
    <>
      <ellipse className="sprite-arm-left" cx="36" cy="94" rx="6.5" ry="9" fill={fill} transform="rotate(24 36 94)" />
      <ellipse className="sprite-arm-right" cx="84" cy="94" rx="6.5" ry="9" fill={fill} transform="rotate(-24 84 94)" />
    </>
  );
}

/** 眼睛 + 腮红 + 鼻子 + 嘴 + 举手：三只共用，参数化位置与配色。 */
function Face({
  cheek,
  nose,
  noseSize = [3, 2.2],
  mouthStroke,
  eyeColor = "#40291d",
}: {
  cheek: string;
  nose: string;
  noseSize?: [number, number];
  mouthStroke: string;
  eyeColor?: string;
}) {
  return (
    <g className="sprite-face">
      <g className="sprite-eye sprite-eye-left">
        <ellipse cx="46" cy="70" rx="4.8" ry="5.8" fill={eyeColor} />
        <circle cx="47.8" cy="67.6" r="1.8" fill="#ffffff" />
      </g>
      <g className="sprite-eye sprite-eye-right">
        <ellipse cx="74" cy="70" rx="4.8" ry="5.8" fill={eyeColor} />
        <circle cx="75.8" cy="67.6" r="1.8" fill="#ffffff" />
      </g>
      <ellipse cx="36" cy="82" rx="7.5" ry="4.5" fill={cheek} />
      <ellipse cx="84" cy="82" rx="7.5" ry="4.5" fill={cheek} />
      <ellipse cx="60" cy="77.5" rx={noseSize[0]} ry={noseSize[1]} fill={nose} />

      {/* 平时抿着的小嘴 */}
      <path className="sprite-mouth-closed" d="M53 84Q60 88.5 67 84"
            stroke={mouthStroke} strokeWidth="2.6" strokeLinecap="round" fill="none" />

      {/* 拖着文件靠近时张大嘴巴 */}
      <g className="sprite-mouth-open">
        <ellipse cx="60" cy="92" rx="12.5" ry="11" fill="#692b2b" />
        <ellipse cx="60" cy="98" rx="6.5" ry="5" fill="#ff8fa3" />
      </g>

      {/* 举起小手指向嘴巴 */}
      <g className="sprite-point">
        <path d="M93 90Q93 76 84 78" stroke={mouthStroke === "#7a4a24" ? "#f2ad6b" : nose}
              strokeWidth="9" strokeLinecap="round" fill="none" />
        <circle cx="84" cy="79" r="6" fill={mouthStroke === "#7a4a24" ? "#f2ad6b" : nose} />
        <path d="M81 80.5L71 86" stroke={mouthStroke === "#7a4a24" ? "#f2ad6b" : nose}
              strokeWidth="5" strokeLinecap="round" />
      </g>
    </g>
  );
}

/* ------------------------------------------------------------------ 仓鼠 */

export function HamsterSprite() {
  return (
    <svg viewBox="0 0 120 128" role="img" aria-hidden="true">
      <defs>
        <FurDefs id="furHamster" stops={["#ffe9c4", "#ffd08e", "#f3ae63"]} />
        <CheekDef id="cheekHamster" />
      </defs>
      <GroundShadow />
      <g className="sprite-tail">
        <circle cx="97" cy="94" r="7.5" fill="#f7b87e" />
        <circle cx="97" cy="94" r="4" fill="#ffdcae" />
      </g>
      <Legs fill="#eda866" />
      <g className="sprite-body-group">
        <circle cx="37" cy="43" r="11.5" fill="#ffcf8d" />
        <circle cx="37" cy="43" r="5.5" fill="#ffb9c6" />
        <circle cx="83" cy="43" r="11.5" fill="#ffcf8d" />
        <circle cx="83" cy="43" r="5.5" fill="#ffb9c6" />
        <Body fur="url(#furHamster)" belly="#fff3da" />
        <Arms fill="#f2ad6b" />
        <Face cheek="url(#cheekHamster)" nose="#e98a95" mouthStroke="#7a4a24" />
      </g>
    </svg>
  );
}

/* ------------------------------------------------------------------ 小猫 */
/* 蓝猫团子：正面坐姿。尖耳 + 两侧炸毛腮 + 额头 M 虎斑 + 红项圈金铃铛，
   尾巴从身后绕到右前方。与仓鼠的区别全在轮廓细节和配饰，不靠改变朝向。 */

const CAT_FUR = "#c9d1de";
const CAT_FUR_DARK = "#aeb8c8";
const CAT_STRIPE = "#98a4b9";

export function CatSprite() {
  return (
    <svg viewBox="0 0 120 128" role="img" aria-hidden="true">
      <defs>
        <FurDefs id="furCat" stops={["#eef1f6", "#d7dde8", "#bfc8d6"]} />
        <CheekDef id="cheekCat" />
      </defs>
      <GroundShadow />

      {/* 尾巴：从身后沿地面绕到右前方，尾尖上翘留白 */}
      <g className="sprite-tail">
        <path d="M82 104C96 114 110 108 109 96C108.5 89 104 85 99 86"
              stroke={CAT_FUR_DARK} strokeWidth="10" strokeLinecap="round" fill="none" />
        <circle cx="99" cy="86" r="5.2" fill="#ffffff" />
      </g>

      {/* 后脚：从身体两侧露出 */}
      <g className="sprite-legs">
        <ellipse className="sprite-leg sprite-leg-left" cx="37" cy="112" rx="11" ry="8" fill={CAT_FUR_DARK} />
        <ellipse className="sprite-leg sprite-leg-right" cx="83" cy="112" rx="11" ry="8" fill={CAT_FUR_DARK} />
      </g>

      <g className="sprite-body-group">
        {/* 坐姿的梨形身体 */}
        <path d="M60 64C44 64 34 84 33 100c-1 11 12 17 27 17s28-6 27-17C86 84 76 64 60 64z"
              fill="url(#furCat)" />
        {/* 胸口白毛 */}
        <path d="M60 78c-9 0-14 8-14 17 0 7 6 12 14 12s14-5 14-12c0-9-5-17-14-17z" fill="#ffffff" />

        {/* 红项圈 + 金铃铛 */}
        <path d="M35 79Q60 89 85 79L85 85Q60 95 35 85Z" fill="#ee6f6f" />
        <path d="M35 79Q60 89 85 79L85 82Q60 92 35 82Z" fill="#f58c8c" />
        <circle cx="60" cy="94" r="5.4" fill="#ffd66b" />
        <path d="M56.5 95.5h7" stroke="#d9a53a" strokeWidth="1.6" strokeLinecap="round" />
        <circle cx="60" cy="98" r="1.4" fill="#d9a53a" />

        {/* 前爪：并拢在胸前，带粉肉垫 */}
        <ellipse className="sprite-arm-left" cx="50" cy="108" rx="7.5" ry="8.5" fill={CAT_FUR} />
        <ellipse className="sprite-arm-right" cx="70" cy="108" rx="7.5" ry="8.5" fill={CAT_FUR} />
        <ellipse className="sprite-arm-left" cx="50" cy="111" rx="3" ry="3.2" fill="#ffb9c6" />
        <ellipse className="sprite-arm-right" cx="70" cy="111" rx="3" ry="3.2" fill="#ffb9c6" />

        {/* 两侧炸毛腮 */}
        <path d="M40 33Q28 37 21 47Q32 48 37 51Q29 55 21 62Q33 63 40 66Z" fill={CAT_FUR} />
        <path d="M80 33Q92 37 99 47Q88 48 83 51Q91 55 99 62Q87 63 80 66Z" fill={CAT_FUR} />

        {/* 尖耳朵 */}
        <path d="M27 40L25 7L51 22Z" fill={CAT_FUR} />
        <path d="M31 35L30 14L45 23Z" fill="#ffb9c6" />
        <path d="M93 40L95 7L69 22Z" fill={CAT_FUR} />
        <path d="M89 35L90 14L75 23Z" fill="#ffb9c6" />

        {/* 头 */}
        <ellipse cx="60" cy="44" rx="32" ry="27" fill="url(#furCat)" />

        {/* 额头 M 虎斑 */}
        <path d="M50 23L52 33M60 20.5L60 32M70 23L68 33"
              stroke={CAT_STRIPE} strokeWidth="3.2" strokeLinecap="round" />

        <g className="sprite-face">
          {/* 白色口鼻 */}
          <ellipse cx="60" cy="62" rx="13" ry="9.5" fill="#ffffff" />

          <g className="sprite-eye sprite-eye-left">
            <ellipse cx="46" cy="50" rx="5.4" ry="6.4" fill="#40291d" />
            <circle cx="47.8" cy="47.6" r="2.1" fill="#ffffff" />
            <circle cx="44.4" cy="52.6" r="1" fill="#ffffff" opacity="0.7" />
          </g>
          <g className="sprite-eye sprite-eye-right">
            <ellipse cx="74" cy="50" rx="5.4" ry="6.4" fill="#40291d" />
            <circle cx="75.8" cy="47.6" r="2.1" fill="#ffffff" />
            <circle cx="72.4" cy="52.6" r="1" fill="#ffffff" opacity="0.7" />
          </g>
          <ellipse cx="35" cy="60" rx="7" ry="4.2" fill="url(#cheekCat)" />
          <ellipse cx="85" cy="60" rx="7" ry="4.2" fill="url(#cheekCat)" />

          {/* 粉鼻 */}
          <path d="M56.5 57L63.5 57L60 61Z" fill="#e98a95" strokeLinejoin="round" stroke="#e98a95" strokeWidth="1.5" />

          {/* 胡须 */}
          <path d="M44 61L26 58M44 64.5L25 64.5M44 68L26 71M76 61L94 58M76 64.5L95 64.5M76 68L94 71"
                stroke={CAT_STRIPE} strokeWidth="1.6" strokeLinecap="round" />

          {/* 抿着的 w 形小嘴 */}
          <path className="sprite-mouth-closed" d="M53 62Q56.5 66.5 60 62Q63.5 66.5 67 62"
                stroke="#7a4a24" strokeWidth="2.4" strokeLinecap="round" fill="none" />

          {/* 张大嘴 */}
          <g className="sprite-mouth-open">
            <ellipse cx="60" cy="71" rx="12" ry="10" fill="#692b2b" />
            <ellipse cx="60" cy="76" rx="6.5" ry="4.5" fill="#ff8fa3" />
            <path d="M51.5 63.5L53.5 67L55.5 63.5Z" fill="#ffffff" />
            <path d="M64.5 63.5L66.5 67L68.5 63.5Z" fill="#ffffff" />
          </g>

          {/* 举起小爪指向嘴巴 */}
          <g className="sprite-point">
            <path d="M90 100Q94 86 84 82" stroke={CAT_FUR} strokeWidth="9"
                  strokeLinecap="round" fill="none" />
            <circle cx="84" cy="83" r="6" fill={CAT_FUR} />
            <path d="M81 84L71 89" stroke={CAT_FUR} strokeWidth="5" strokeLinecap="round" />
          </g>
        </g>
      </g>
    </svg>
  );
}

/* ------------------------------------------------------------------ 小狗 */
/* 小奶狗：正面。两侧垂耳 + 单眼棕斑 + 吐舌头 + 蓝绿三角巾 + 白袜子 + 竖尾白尖。 */

const DOG_FUR = "#f1c283";
const DOG_DARK = "#8a5a33";
const DOG_CREAM = "#fff7ea";

export function DogSprite() {
  return (
    <svg viewBox="0 0 120 128" role="img" aria-hidden="true">
      <defs>
        <FurDefs id="furDog" stops={["#fde4b6", "#f4c785", "#e6aa62"]} />
        <CheekDef id="cheekDog" />
      </defs>
      <GroundShadow />

      {/* 尾巴：从身后翘起，尾尖留白 */}
      <g className="sprite-tail">
        <path d="M86 98C98 96 105 87 102 76"
              stroke="#e6aa62" strokeWidth="10" strokeLinecap="round" fill="none" />
        <circle cx="102" cy="76" r="5.5" fill={DOG_CREAM} />
      </g>

      {/* 白袜子 */}
      <g className="sprite-legs">
        <ellipse className="sprite-leg sprite-leg-left" cx="40" cy="111" rx="10" ry="9" fill={DOG_CREAM} />
        <ellipse className="sprite-leg sprite-leg-right" cx="80" cy="111" rx="10" ry="9" fill={DOG_CREAM} />
      </g>

      <g className="sprite-body-group">
        <ellipse cx="60" cy="94" rx="27" ry="21" fill="url(#furDog)" />
        <ellipse cx="60" cy="103" rx="15" ry="11" fill={DOG_CREAM} />

        {/* 蓝绿三角巾 */}
        <path d="M35 79L85 79L60 105Z" fill="#6ec6d9" />
        <path d="M35 79L85 79L83.5 84L36.5 84Z" fill="#58b3c7" />

        {/* 前爪 */}
        <ellipse className="sprite-arm-left" cx="38" cy="102" rx="7" ry="8" fill={DOG_FUR} />
        <ellipse className="sprite-arm-right" cx="82" cy="102" rx="7" ry="8" fill={DOG_FUR} />

        {/* 垂耳：挂在头两侧 */}
        <ellipse cx="27" cy="50" rx="10" ry="20" fill={DOG_DARK} transform="rotate(14 27 50)" />
        <ellipse cx="93" cy="50" rx="10" ry="20" fill={DOG_DARK} transform="rotate(-14 93 50)" />

        {/* 头 */}
        <ellipse cx="60" cy="50" rx="32" ry="27" fill="url(#furDog)" />
        {/* 右眼棕斑 */}
        <ellipse cx="76" cy="49" rx="12" ry="13" fill="#a5642f" />

        <g className="sprite-face">
          {/* 浅色口鼻 */}
          <ellipse cx="60" cy="64" rx="15" ry="11" fill={DOG_CREAM} />

          <g className="sprite-eye sprite-eye-left">
            <ellipse cx="45" cy="49" rx="5.4" ry="6.4" fill="#40291d" />
            <circle cx="46.8" cy="46.6" r="2.1" fill="#ffffff" />
            <circle cx="43.4" cy="51.6" r="1" fill="#ffffff" opacity="0.7" />
          </g>
          <g className="sprite-eye sprite-eye-right">
            <ellipse cx="76" cy="49" rx="5.4" ry="6.4" fill="#40291d" />
            <circle cx="77.8" cy="46.6" r="2.1" fill="#ffffff" />
            <circle cx="74.4" cy="51.6" r="1" fill="#ffffff" opacity="0.7" />
          </g>
          <ellipse cx="33" cy="60" rx="7" ry="4.2" fill="url(#cheekDog)" />
          <ellipse cx="87" cy="60" rx="7" ry="4.2" fill="url(#cheekDog)" />

          {/* 黑鼻头 */}
          <ellipse cx="60" cy="58" rx="5.2" ry="4" fill="#3b2a20" />
          <ellipse cx="58.2" cy="56.8" rx="1.6" ry="1" fill="#ffffff" opacity="0.5" />

          {/* w 形嘴 + 吐舌头 */}
          <g className="sprite-mouth-closed">
            <path d="M52 63.5Q56 68 60 63.5Q64 68 68 63.5"
                  stroke="#7a4a24" strokeWidth="2.4" strokeLinecap="round" fill="none" />
            <path d="M56 66C56 74 57.5 78 60 78C62.5 78 64 74 64 66Z" fill="#ff8fa3" />
            <path d="M60 68L60 73" stroke="#e9768c" strokeWidth="1.2" strokeLinecap="round" />
          </g>

          {/* 张大嘴 */}
          <g className="sprite-mouth-open">
            <ellipse cx="60" cy="72" rx="12.5" ry="10.5" fill="#692b2b" />
            <ellipse cx="60" cy="77" rx="6.5" ry="4.5" fill="#ff8fa3" />
          </g>

          {/* 举起小爪指向嘴巴 */}
          <g className="sprite-point">
            <path d="M90 100Q94 86 84 82" stroke={DOG_FUR} strokeWidth="9"
                  strokeLinecap="round" fill="none" />
            <circle cx="84" cy="83" r="6" fill={DOG_FUR} />
            <path d="M81 84L71 89" stroke={DOG_FUR} strokeWidth="5" strokeLinecap="round" />
          </g>
        </g>
      </g>
    </svg>
  );
}


/** 按 id 取对应形象；未知 id 回落到仓鼠。 */
export function SpriteAvatar({ id }: { id: SpriteAvatarId }) {
  if (id === "cat") return <CatSprite />;
  if (id === "dog") return <DogSprite />;
  return <HamsterSprite />;
}
