export const goldFamilies = {
  both:'Profile breakout and reversal',
  breakout:'Profile breakout',
  reversal:'Profile reversal',
  channel_reversal:'Channel reversal',
  channel_profile_reversal:'Channel + profile reversal',
  structure_breakout:'Structure breakout',
  structure_reversal:'Structure reversal',
  liquidity_sweep:'Liquidity sweep',
  hybrid:'Profile and structure breakout',
}
export const goldFamilyLabel = (family: string) => goldFamilies[family as keyof typeof goldFamilies] ?? family
