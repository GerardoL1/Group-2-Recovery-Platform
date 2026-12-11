import { StyleSheet, View } from 'react-native';

import { useApi } from '../../api/useApi';
import { Page, PageState } from '../../components/Page';
import { STATUS_WORD } from '../../components/Readiness';
import { SectionHeader } from '../../components/SectionHeader';
import { SubPageHeader } from '../../components/SubPageHeader';
import { Text } from '../../components/Text';
import { dayLabel } from '../../lib/format';
import { useLoad } from '../../lib/useLoad';
import { useTheme } from '../../theme/theme';
import { radius } from '../../theme/tokens';
import { WhatMoved } from './WhatMoved';

/**
 * Why this score: the explanation, what moved the score and how it works.
 * This is Figma's placeholder version: the text comes from a template, so it isn't labelled as written by AI.
 */
export default function WhyScreen() {
  const api = useApi();
  const { colors, isWide } = useTheme();
  const today = useLoad(() => api.today(), api);
  const t = today.data;
  const header = <SubPageHeader back="Today" home="/today" label="Readiness" title={t?.readiness?.score != null
    ? `Why your score is ${STATUS_WORD[t.readiness.status].toLowerCase()}` : 'Why this score'}
    detail={t?.readiness?.score != null && t.night_date
      ? `${dayLabel(t.night_date)} · readiness ${t.readiness.score} · ${STATUS_WORD[t.readiness.status].toLowerCase()}`
      : undefined} />;

  if (!t) return <Page>{header}<PageState loading={today.loading} error={today.error} onRetry={today.reload} /></Page>;
  if (!t.readiness || t.readiness.score === null || !t.night_date) {
    return (
      <Page>
        {header}
        <Text variant="body" color="textSecondary">There&apos;s no score to explain yet.</Text>
      </Page>
    );
  }

  return (
    <Page>
      {header}
      {t.reason ? <Text variant="bodyLarge">{t.reason}</Text> : null}
      <Text variant="bodySmall" color="textSecondary" style={styles.source}>
        {`Written from the numbers ${isWide ? 'on this page' : 'below'}. It can be wrong, and it isn’t medical advice.`}
      </Text>
      <View style={styles.space24}><WhatMoved today={t} /></View>
      <View style={[styles.panel, styles.space12, { backgroundColor: colors.surface }]}>
        <SectionHeader title="How the score works" />
        <Text variant="body" color="textSecondary">
          The score compares last night with your own usual from the previous 28 nights.{' '}
          {t.readiness?.placeholder === false
            ? 'A model trained on hundreds of people’s morning answers weighs each measure by how much it tends to '
              + 'change how they feel, and a big sweat loss the day before can take off up to 5 points.'
            : 'Each measure moves it up or down by how far it was from your usual. The formula is a placeholder '
              + 'while the team builds the model.'}
        </Text>
      </View>
    </Page>
  );
}

const styles = StyleSheet.create({
  source: { marginTop: 12 },
  panel: { borderRadius: radius.lg, paddingHorizontal: 16, paddingBottom: 16 },
  space24: { marginTop: 24 },
  space12: { marginTop: 12 },
});
