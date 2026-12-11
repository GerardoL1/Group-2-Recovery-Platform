/**
 * Profile > Your data > Delete my data. Deletes everything the server has about this person, then signs out so
 * the app starts over at Setup. Not drawn in Figma yet, so it follows the other Profile sub-pages.
 */
import { router } from 'expo-router';
import { useState } from 'react';
import { Pressable, ScrollView, StyleSheet, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { useApi } from '../../api/useApi';
import { Button } from '../../components/Button';
import { LiveText } from '../../components/LiveText';
import { SubPageHeader } from '../../components/SubPageHeader';
import { Text } from '../../components/Text';
import { errorText } from '../../lib/useLoad';
import { useSession } from '../../state/session';
import { useTheme } from '../../theme/theme';

const WHAT = 'Your Apple Watch readings, nightly scores, check-ins, workouts and ratings, sweat data and muscle '
  + 'tests, and your profile. It can’t be undone, so export your data first if you want a copy.';

export default function DeleteDataScreen() {
  const api = useApi();
  const session = useSession();
  const { colors, isWide } = useTheme();
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function leave() {
    if (router.canGoBack()) router.back();
    else router.replace('/profile');
  }

  async function remove() {
    setDeleting(true);
    setError(null);
    try {
      await api.deleteMyData();
      await session.signOut();
      router.replace('/setup');
    } catch (e) {
      setError(`Couldn’t delete. ${errorText(e)}`);
      setDeleting(false);
    }
  }

  const body = (
    <View>
      <SubPageHeader back="Profile" label="Your data" title="Delete my data"
        intro="This deletes everything the app has stored about you." />
      <Text variant="body" color="textSecondary" style={styles.what}>{WHAT}</Text>
      {error ? <LiveText error variant="bodySmall" color="low" style={styles.error}>{error}</LiveText> : null}
      <View style={[styles.actions, isWide && styles.actionsWide]}>
        <Button title="Delete everything" busy={deleting} busyTitle="Deleting…" onPress={remove} />
        <Pressable accessibilityRole="button" onPress={leave} disabled={deleting} style={styles.cancel}>
          <Text variant="button" color="textSecondary">Cancel</Text>
        </Pressable>
      </View>
    </View>
  );

  return (
    <SafeAreaView edges={['bottom']} style={[styles.fill, { backgroundColor: colors.canvas }]}>
      <ScrollView style={styles.fill} contentContainerStyle={isWide ? styles.wideContent : styles.phoneContent}>
        <View style={isWide ? styles.wideColumn : undefined}>{body}</View>
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  what: { marginTop: 16, maxWidth: 560 },
  error: { marginTop: 16 },
  actions: { marginTop: 28, gap: 8 },
  actionsWide: { flexDirection: 'row', alignItems: 'center' },
  cancel: { minHeight: 44, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 12 },
  wideContent: { paddingHorizontal: 48, paddingTop: 40, paddingBottom: 40 },
  wideColumn: { width: '100%', maxWidth: 1112, alignSelf: 'center' },
  phoneContent: { paddingHorizontal: 20, paddingTop: 16, paddingBottom: 24 },
});
