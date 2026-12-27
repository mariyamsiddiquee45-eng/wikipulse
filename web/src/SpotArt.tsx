const ink = 'var(--night, #16172a)'
const orange = 'var(--orange, #ff653e)'
const lime = 'var(--lime, #c5fc83)'
const cream = 'var(--spot-cream, #fff2cf)'
const melon = 'var(--spot-melon, #ffb370)'
const sky = 'var(--spot-sky, #79dafa)'
const iris = 'var(--spot-iris, #929aff)'
const glint = 'M0-16Q2-2 13 0Q2 2 0 16Q-2 2-13 0Q-2-2 0-16Z'

function Clapperboard() {
  return (
    <g transform="rotate(-10 100 100)">
      <path fill={iris} d="M35 96H171V159L163 168H35Z" />
      <path fill={orange} stroke={ink} d="M28 96H164V160H28Z" />
      <path fill={melon} d="M31 108H161V117H31Z" />
      <path stroke={ink} d="M41 130H151M76 131V150M124 131V150" />
      <path stroke={cream} d="M42 143H62M90 143H109M138 143H149" />
      <path fill={cream} d="M27 84H165V108H27Z" />
      <path d="M38 86H56L70 106H52ZM75 86H93L107 106H89ZM112 86H130L144 106H126ZM149 86H163V106Z" />
      <g transform="rotate(-20 39 84)">
        <path fill={cream} d="M27 61H165V83H27Z" />
        <path d="M36 81L50 63H68L54 81ZM73 81L87 63H105L91 81ZM110 81L124 63H142L128 81ZM147 81L161 63H163V81Z" />
      </g>
      <path fill={sky} stroke={ink} d="M24 104V74L35 69L59 104Z" />
      <circle cx="34" cy="81" r="3" />
      <circle cx="39" cy="95" r="4" />
      <path stroke={lime} d="M147 64L163 50M155 73L177 71M135 59L139 51" />
    </g>
  )
}

function Football() {
  return (
    <>
      <path fill={orange} d="M9 141L98 66L149 133L29 186L71 144L17 164L52 128Z" />
      <path fill={melon} d="M39 143L105 92L127 125L66 157L88 128Z" />
      <path stroke={lime} d="M15 111L51 83M85 175L118 157" />
      <g transform="translate(114 86) rotate(-16)">
        <circle r="64" fill={cream} />
        <path fill={iris} d="M21-60A64 64 0 0 1-55 32C9 65 70-8 21-60Z" />
        <path
          stroke={ink}
          strokeWidth="3"
          fill="none"
          d="M-7-26L-6-54M14-10L46-21M8 13L26 39M-19 14L-34 37M-27-12L-50-23M-46-33L-21-53M10-54L43-34M54-9L49 26M14 49L-18 49M-49 24L-55-7"
        />
        <path d="M-7-29L17-12L9 16H-21L-30-13ZM-26-57Q-8-64 12-62L13-54L-6-44L-24-51ZM-61-10L-57-25L-49-37L-42-21L-54-5ZM38-32L44-42Q56-32 61-11L53-5L39-14ZM21 34L48 21L50 34Q38 51 21 57L13 47ZM-49 22L-28 33L-17 51L-27 56Q-46 47-55 32Z" />
        <circle r="64" fill="none" stroke={ink} />
      </g>
    </>
  )
}

function Record() {
  return (
    <>
      <g transform="translate(90 108) rotate(-26)">
        <circle cy="6" r="69" fill={orange} />
        <circle r="69" stroke={iris} strokeWidth="6" />
        <path fill={iris} d="M-31-55Q-15-64 2-63L0-31L-14-27ZM31 55Q15 64-2 63L0 31L14 27Z" />
        <path stroke={sky} d="M12-60L6-32M-12 60L-6 32" />
        <path
          fill="none"
          stroke={iris}
          strokeWidth="2.5"
          d="M-57 22A61 61 0 0 1-45-41M-47 30A56 56 0 0 1-54-15M-44-5Q-43-20-32-30M36 41A55 55 0 0 0 54-10M33 30Q52 11 40-21"
        />
        <circle r="28" fill={orange} />
        <path fill={melon} d="M-28 0A28 28 0 0 1 28 0Z" />
        <path fill="none" stroke={cream} d="M-16 11Q0 26 16 11" />
        <circle r="6" />
      </g>
      <path
        fill={lime}
        stroke={ink}
        strokeWidth="6"
        paintOrder="stroke"
        d="M123 42L175 18V70C175 86 146 92 146 77Q146 64 166 64V43L132 59V89C132 106 103 111 103 96Q103 83 123 83Z"
      />
      <path stroke={cream} d="M47 31L65 23M75 20L82 19" />
    </>
  )
}

function Controller() {
  return (
    <g transform="rotate(-15 100 100)">
      <path
        fill="none"
        stroke={sky}
        strokeWidth="6"
        d="M98 76C99 50 64 60 73 38C80 22 114 50 120 28Q122 22 118 15"
      />
      <path
        fill={iris}
        d="M45 69L158 69Q173 71 184 152Q186 184 161 175L127 141H75L40 174Q12 182 19 144Z"
      />
      <path
        fill={cream}
        stroke={ink}
        d="M23 111C30 69 38 55 65 60Q100 68 135 60C162 55 170 69 177 111L182 146Q182 177 157 160L128 132H72L43 160Q18 177 18 146Z"
      />
      <path fill={melon} d="M45 88Q55 62 84 73L131 69Q153 64 160 89L134 118L63 115Z" />
      <circle cx="59" cy="96" r="29" fill={sky} />
      <path d="M52 75H66V89H80V103H66V117H52V103H38V89H52Z" />
      <circle cx="141" cy="96" r="30" />
      <circle cx="141" cy="81" r="7" fill={lime} />
      <circle cx="141" cy="111" r="7" fill={sky} />
      <circle cx="126" cy="96" r="7" fill={iris} />
      <circle cx="156" cy="96" r="7" fill={orange} />
      <path stroke={ink} strokeWidth="6" d="M94 108L98 104M102 96L106 92" />
      <path stroke={orange} d="M25 65L15 57M35 53L29 39M44 45V37" />
    </g>
  )
}

function Globe({ pin }: { pin: boolean }) {
  return (
    <>
      {!pin && (
        <>
          <path fill={melon} d="M89 148H103L110 170L136 179V185H56V179L82 170Z" />
          <path fill={orange} d="M55 180H137V188H55Z" />
          <path fill="none" stroke={cream} strokeWidth="7" d="M133 22A76 76 0 1 0 69 160L136 16" />
        </>
      )}
      <g
        transform={
          pin ? 'translate(93 102) rotate(-15) scale(1.13)' : 'translate(101 91) rotate(24)'
        }
      >
        <circle r="65" fill={sky} stroke={ink} />
        <path fill={iris} d="M45-46A65 65 0 0 1-50 41C17 68 73 0 45-46Z" />
        <path
          fill={lime}
          d="M-62-14L-55-29L-39-45L-22-43L-24-33L-37-21L-36-9L-44-3L-36 6L-42 11L-57-2ZM-39 11L-25 12L-12 22L-22 34L-24 46L-34 51L-35 33L-46 24ZM-8-21L5-29L-1-38L13-55L22-49L14-38L32-44L45-40L55-24L50-11L36-15L31-4L25-14L14-12L8-22ZM-9-13L12-10L23 4L33 4L24 16L19 36L8 44L2 30L0 14L-12 13L-20 3ZM31 23L37 18L34 31L28 34Z"
        />
        <path
          fill="none"
          stroke={ink}
          strokeWidth="2"
          opacity=".45"
          d="M0-64C-40-48-40 48 0 64C40 48 40-48 0-64ZM-64 0Q0 19 64 0M-56-29Q0-12 56-29M-54 34Q0 50 54 34"
        />
        <path fill="none" stroke={cream} d="M-54-20Q-46-43-25-52" />
      </g>
      {pin && (
        <g transform="rotate(13 143 49)">
          <path
            fill={orange}
            stroke={ink}
            d="M143 98C138 90 112 65 112 46A31 31 0 1 1 174 46C174 65 148 90 143 98Z"
          />
          <circle cx="143" cy="46" r="14" fill={cream} />
          <circle cx="143" cy="46" r="8" />
        </g>
      )}
    </>
  )
}

function Telescope() {
  return (
    <>
      <circle cx="78" cy="37" r="16" fill={iris} />
      <path stroke={lime} fill="none" d="M56 43Q42 60 80 42T96 26" />
      <path fill={sky} d="M89 104L100 110L48 183H37ZM100 99L150 177H138L94 111Z" />
      <path fill={iris} d="M90 111H102L97 187H88Z" />
      <g transform="rotate(-29 96 99)">
        <path fill={iris} d="M15 92H65V108H15Z" />
        <path fill={cream} d="M13 87H23V113H13ZM40 85H94V115H40Z" />
        <path fill={orange} d="M64 78L165 68V132L64 122Z" />
        <path fill={melon} d="M68 81L164 72V90L68 94Z" />
        <path stroke={cream} d="M80 86L126 82" />
        <path fill={lime} stroke={ink} d="M146 66H166V134H146Z" />
        <ellipse cx="166" cy="100" rx="14" ry="34" fill={sky} stroke={ink} />
        <path fill="none" stroke={cream} d="M162 81Q158 89 160 106" />
      </g>
      <circle cx="96" cy="107" r="13" fill={cream} stroke={ink} />
      <circle cx="96" cy="107" r="5" />
    </>
  )
}

function Flower() {
  return (
    <>
      <path stroke={lime} fill="none" strokeWidth="7" d="M68 184Q100 143 104 78" />
      <path fill={lime} d="M82 163Q16 152 19 85Q80 93 82 163Z" />
      <path fill={sky} d="M81 168Q100 112 170 121Q146 172 81 168Z" />
      <path
        stroke={ink}
        fill="none"
        d="M34 106L79 161M102 155L149 132M53 127L52 111M124 144L136 148"
      />
      <g transform="translate(113 71) rotate(16)">
        <path
          fill={orange}
          d="M-16-33C-42-75 35-78 18-33C48-73 83-7 38-6C82 8 43 66 19 32C37 74-36 73-18 32C-50 72-81 6-37 6C-86-3-43-72-16-33Z"
        />
        <path
          fill={melon}
          d="M0-55L9-21L42-30L22-4L47 21L13 16L0 49L-12 18L-45 28L-21 0L-43-27L-10-20Z"
        />
        <circle r="24" fill={cream} stroke={ink} />
        <path stroke={ink} strokeWidth="6" d="M-11-7H-10M4-12H5M-1 1H0M12 5H13M-9 12H-8" />
      </g>
    </>
  )
}

function Book() {
  return (
    <g transform="rotate(-11 100 100)">
      <path fill={orange} d="M17 66L97 69L184 63V163L116 171Q100 181 84 171L17 163Z" />
      <path
        fill={iris}
        stroke={ink}
        d="M24 56Q64 48 99 77Q133 49 176 56V153Q125 150 99 168Q72 150 24 153Z"
      />
      <path
        fill={cream}
        stroke={ink}
        d="M32 44Q71 43 99 73Q129 43 168 44V142Q132 140 99 166Q69 140 32 142Z"
      />
      <path fill={melon} d="M88 66L99 76L109 67L104 158L99 162L93 157Z" />
      <path stroke={ink} d="M99 76V161" />
      <path fill={sky} d="M42 60Q65 62 80 76V116Q62 105 42 105Z" />
      <circle cx="55" cy="77" r="8" fill={orange} />
      <path d="M42 105L58 88L65 98L75 88L80 94V116Q62 105 42 105Z" />
      <path
        fill="none"
        stroke={ink}
        d="M43 121Q62 121 77 131M118 94Q136 82 155 81M118 108Q136 96 155 95M118 122L134 114"
      />
      <path fill={orange} d="M129 53L146 46V83L137 76L129 86Z" />
      <path stroke={lime} d="M78 33L87 47M104 21L101 42M126 33L115 45" />
    </g>
  )
}

function Hourglass() {
  return (
    <g transform="rotate(16 100 100)">
      <path stroke={iris} strokeWidth="8" d="M48 36V166M152 36V166" />
      <path
        fill={sky}
        stroke={ink}
        d="M57 34H143C143 86 109 88 109 100S143 114 143 166H57C57 114 91 112 91 100S57 86 57 34Z"
      />
      <path
        fill={orange}
        d="M66 59Q83 65 134 51C129 77 102 83 102 99H98C97 84 75 80 66 59ZM61 163C73 148 83 149 100 136Q116 148 139 163Z"
      />
      <path stroke={orange} d="M100 98V111M100 120V123M100 132V137" />
      <path stroke={cream} fill="none" d="M66 45Q70 67 83 76M67 143Q69 132 79 123" />
      <path fill={melon} stroke={ink} d="M34 21H166V38H34ZM34 162H166V179H34Z" />
      <path fill={orange} d="M36 31H164V36H36ZM36 172H164V177H36Z" />
    </g>
  )
}

function Briefcase() {
  return (
    <g transform="rotate(-13 100 100)">
      <path
        fill="none"
        stroke={melon}
        strokeWidth="11"
        d="M72 73V47Q72 40 79 40H121Q128 40 128 47V73"
      />
      <rect x="28" y="69" width="153" height="100" rx="11" fill={iris} />
      <rect x="21" y="61" width="153" height="100" rx="11" fill={orange} stroke={ink} />
      <path fill={melon} stroke={ink} d="M21 73Q21 61 33 61H162Q174 61 174 73V100L98 119L21 100Z" />
      <path stroke={ink} d="M51 111V158M144 111V158" />
      <rect x="81" y="100" width="34" height="28" rx="5" stroke={ink} fill={cream} />
      <path fill={lime} stroke={ink} d="M135 136L161 118L174 131L159 157L130 163L119 150Z" />
      <circle cx="158" cy="134" r="4" />
      <path stroke={cream} fill="none" d="M160 135Q187 132 175 91" />
    </g>
  )
}

function Newspaper() {
  return (
    <g transform="rotate(-13 100 100)">
      <path fill={iris} d="M63 76H186V153Q186 176 167 176H63Z" />
      <path fill={cream} stroke={ink} d="M27 32H162V153Q162 174 176 174H43Q27 174 27 157Z" />
      <path fill={orange} d="M39 43H150V64H39Z" />
      <path d="M40 74H150V79H40ZM40 90H101V140H40Z" />
      <path fill={iris} d="M42 120L53 106L68 114L83 91L99 104V138H42Z" />
      <path fill={sky} d="M42 133L61 122L71 125L99 108V138H42Z" />
      <circle cx="54" cy="102" r="8" fill={lime} />
      <path stroke={ink} d="M113 93H148M113 105H148M113 117H148M113 129H135M42 153H145" />
    </g>
  )
}

function Camera() {
  return (
    <g transform="rotate(-13 100 100)">
      <path fill={iris} d="M31 77H183V152L173 164H31Z" />
      <path fill={orange} stroke={ink} d="M22 64H69L81 39H128L140 64H175V155H22Z" />
      <path fill={cream} d="M24 66H70L82 41H127L139 66H173V91H24Z" />
      <path fill={melon} d="M24 135H173V152H24Z" />
      <path fill={sky} d="M33 51H57V62H33Z" />
      <path d="M88 50H121V63H88Z" />
      <circle cx="43" cy="79" r="7" fill={orange} />
      <circle cx="106" cy="111" r="43" />
      <circle cx="106" cy="108" r="36" fill={iris} stroke={cream} />
      <circle cx="106" cy="108" r="26" />
      <path fill={sky} d="M88 114Q103 124 125 97Q131 118 110 127Q95 130 88 114Z" />
      <circle cx="98" cy="99" r="8" fill={cream} />
      <path stroke={lime} d="M141 42L153 26M155 50L174 43M132 28V20" />
    </g>
  )
}

function Magnifier() {
  return (
    <g transform="rotate(-43 105 87)">
      <path fill={orange} stroke={ink} d="M91 133H119V204Q105 218 91 204Z" />
      <path fill={melon} d="M96 154H103V202H96Z" />
      <path fill={cream} stroke={ink} d="M88 126H122V151H88Z" />
      <circle cx="105" cy="82" r="61" fill={iris} />
      <circle cx="105" cy="77" r="61" fill={sky} stroke={ink} />
      <circle cx="105" cy="77" r="49" />
      <path fill={iris} d="M62 70Q70 35 110 34L62 83ZM128 39L135 45L72 106L68 99Z" />
      <path fill={lime} d={glint} transform="translate(112 86) rotate(31) scale(2)" />
      <path fill={cream} d={glint} transform="translate(125 56) scale(.6)" />
    </g>
  )
}

function illustration(topic: string) {
  switch (topic) {
    case 'Film & TV':
      return <Clapperboard />
    case 'Sport':
      return <Football />
    case 'Music':
      return <Record />
    case 'Tech & games':
      return <Controller />
    case 'World':
    case 'Places':
      return <Globe pin={topic === 'Places'} />
    case 'Science':
      return <Telescope />
    case 'Nature':
      return <Flower />
    case 'Culture':
      return <Book />
    case 'History':
      return <Hourglass />
    case 'Business':
      return <Briefcase />
    case 'Society':
      return <Newspaper />
    case 'People':
      return <Camera />
    default:
      return <Magnifier />
  }
}

/** Decorative topic artwork for the dark reader spotlight. */
export default function SpotArt({ topic }: { topic: string }) {
  return (
    <svg
      viewBox="0 0 200 200"
      className="spot-art"
      aria-hidden="true"
      focusable="false"
      fill={ink}
      strokeWidth="4"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path fill={lime} d={glint} transform="translate(28 41) rotate(11)" />
      <path fill={cream} d={glint} transform="translate(168 166) rotate(12) scale(.82)" />
      <circle cx="46" cy="23" r="3" fill={melon} />
      <circle cx="149" cy="178" r="3.5" fill={iris} />
      {illustration(topic)}
    </svg>
  )
}
